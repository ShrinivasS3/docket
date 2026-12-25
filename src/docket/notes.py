"""Scanning the flat context vault: records, anchors, ids, dates, slugs."""

from __future__ import annotations

import datetime as dt
import os
import re
import tomllib
import unicodedata
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from docket import frontmatter as fm
from docket import gitinfo
from docket.config import Config, DocketError

SKIP_DIRS = {".git", ".obsidian", ".githooks", ".trash", "node_modules"}
MANAGED_STATUSES = {"Completed", "In Progress", "Parked"}
HAND_STATUSES = {"Falsified", "Superseded", "Retracted", "Reviving"}
VERDICTS = ("pending", "supports", "refutes", "inconclusive")
VERDICT_ALIASES = {"supported": "supports"}


@dataclass
class Record:
    path: Path
    fields: dict
    fm_text: str
    body: str
    text: str = ""

    def with_frontmatter(self, fm_text: str) -> str:
        """The full file text with `fm_text` swapped in, original newlines kept."""
        newline = "\r\n" if "\r\n" in self.text else "\n"
        rebuilt = "---\n" + fm_text + "\n---\n" + self.body
        return rebuilt.replace("\n", newline) if newline != "\n" else rebuilt

    @property
    def docket_id(self) -> str | None:
        return fm.get_field(self.fields, "docket_id")

    def anchor(self, key: str) -> str | None:
        names = fm.link_names(self.fields.get(key))
        return names[0] if names else None

    @property
    def category(self) -> str | None:
        return self.anchor("categories")

    @property
    def project(self) -> str | None:
        return self.anchor("type")

    @property
    def status(self) -> str | None:
        return self.anchor("status")

    @property
    def title(self) -> str:
        return (
            fm.get_field(self.fields, "title")
            or fm.get_field(self.fields, "symptom")
            or self.path.stem
        )


@dataclass
class Problem:
    path: Path
    message: str


def today() -> dt.date:
    """Today's date, overridable with DOCKET_TODAY=YYYY-MM-DD for reproducibility."""
    override = os.environ.get("DOCKET_TODAY")
    if override:
        return dt.date.fromisoformat(override)
    return dt.date.today()


def iter_markdown(vault: Path) -> list[Path]:
    found: list[Path] = []
    for root, dirs, files in os.walk(vault):
        dirs[:] = sorted(
            d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")
        )
        for name in sorted(files):
            if name.endswith(".md"):
                found.append(Path(root) / name)
    return found


IGNORE_FILE = ".docketignore"
_OPTED_OUT = re.compile(
    r"""^docket:[ \t]*["']?false["']?[ \t]*(#.*)?\r?$""", re.M | re.I
)


def opted_out(text: str) -> bool:
    """A `docket: false` line: the note stays out of the index and out of recall."""
    return bool(_OPTED_OUT.search(text))


def ignore_patterns(root: Path) -> tuple[str, ...]:
    """Patterns from `<root>/.docketignore`, one per line, `#` for comments."""
    path = root / IGNORE_FILE
    if not path.is_file():
        return ()
    lines = unicodedata.normalize("NFC", path.read_text(encoding="utf-8-sig"))
    patterns = tuple(
        line.strip()
        for line in lines.splitlines()
        if line.strip() and not line.strip().startswith("#")
    )
    for pattern in patterns:
        if pattern.startswith("!"):
            raise DocketError(f"{path}: negation is not supported: {pattern}")
    return patterns


def ignored(path: Path, root: Path, patterns: tuple[str, ...]) -> bool:
    """Whether a .docketignore pattern covers `path`. A trailing `/` matches
    folders only. A pattern with another `/` is relative to the root; one
    without matches a name at any depth. `*` also crosses `/`."""
    parts = unicodedata.normalize("NFC", path.relative_to(root).as_posix()).split("/")
    for pattern in patterns:
        body = pattern.removeprefix("**/").strip("/")
        if "/" in body or pattern.startswith("/"):
            names = ["/".join(parts[: i + 1]) for i in range(len(parts))]
        else:
            names = list(parts)
        if pattern.endswith("/"):
            names = names[:-1]
        if any(fnmatchcase(name, body) for name in names):
            return True
    return False


def hidden(path: Path, root: Path, text: str, patterns: tuple[str, ...]) -> bool:
    """Whether a note is private: matched by .docketignore or `docket: false`."""
    return ignored(path, root, patterns) or opted_out(text)


EXCLUDED_LINE = (
    "excluded (docket: false or .docketignore): left out of recall searches, "
    "list and brief"
)


def anchor_index(vault: Path) -> set[str]:
    """Stems of every markdown file in the vault, Obsidian-style link targets."""
    return {path.stem for path in iter_markdown(vault)}


def load_records(vault: Path) -> tuple[list[Record], list[Problem]]:
    """Every note with a frontmatter mapping, plus problems for malformed ones.
    Notes with no frontmatter (anchors, README) are neither records nor problems.
    """
    if not vault.is_dir():
        raise DocketError(f"context vault not found: {vault}")
    records: list[Record] = []
    problems: list[Problem] = []
    for path in iter_markdown(vault):
        with open(path, encoding="utf-8", newline="") as fh:
            text = fh.read()
        try:
            fm_text, body = fm.split(text)
            if fm_text is None:
                continue
            fields = fm.parse(fm_text)
        except fm.MalformedFrontmatter as exc:
            problems.append(Problem(path, f"malformed frontmatter: {exc}"))
            continue
        records.append(Record(path, fields, fm_text, body, text))
    return records, problems


def load_visible(vault: Path) -> list[Record]:
    """The records that listings and digests may show."""
    records, _ = load_records(vault)
    patterns = ignore_patterns(vault)
    return [r for r in records if not hidden(r.path, vault, r.text, patterns)]


def to_date(value: object) -> dt.date | None:
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value).strip())
    except ValueError:
        return None


SCAFFOLD = "scaffold"


def is_scaffold(record: Record) -> bool:
    """`kind: scaffold` marks phase/infra/repo-setup records: work that lands code
    but tests no hypothesis, so it is never unjudged and never needs a gate."""
    return fm.get_field(record.fields, "kind") == SCAFFOLD


def verdict_pending(record: Record) -> bool:
    """No verdict beyond pending: the field is missing, empty, or `pending`."""
    return fm.get_field(record.fields, "verdict") in (None, "", "pending")


def is_unjudged(record: Record) -> bool:
    """Completed (the branch merged) but nobody has written a verdict."""
    return (
        not is_scaffold(record)
        and record.status == "Completed"
        and verdict_pending(record)
    )


def has_no_gate(record: Record) -> bool:
    """In Progress with no gate written: nothing says what would falsify it."""
    return (
        not is_scaffold(record)
        and record.status == "In Progress"
        and not fm.get_field(record.fields, "gate")
    )


def attended_flag(record: Record) -> bool | None:
    """The record's `attended` field, or None when it has none. Unknown is not
    the same as unattended: a record written before the field existed says
    nothing either way, and belongs in neither filter."""
    value = record.fields.get("attended")
    return value if isinstance(value, bool) else None


def matches_attended(record: Record, want: bool | None) -> bool:
    """`want` None means no filter. Records with no `attended` field never
    match a filter, in either direction."""
    return want is None or attended_flag(record) is want


def is_stub(record: Record) -> bool:
    """A record `docket check` warns about: unjudged or gate-less. Scaffold
    records are neither. Parked, Falsified and other hand-set statuses are
    never stubs."""
    return is_unjudged(record) or has_no_gate(record)


def overdue_gate(record: Record, now: dt.date) -> int | None:
    """Days since gate_date passed when verdict is still pending, else None."""
    gate_date = to_date(record.fields.get("gate_date"))
    verdict = fm.get_field(record.fields, "verdict")
    if gate_date is None or verdict != "pending":
        return None
    days = (now - gate_date).days
    return days if days > 0 else None


_SLUG_STRIP = re.compile(r"[^a-z0-9]+")


def slugify(text: str, limit: int = 60) -> str:
    slug = _SLUG_STRIP.sub("-", text.lower()).strip("-")
    if len(slug) > limit:
        slug = slug[:limit].rstrip("-")
    return slug or "untitled"


def titleize(slug: str) -> str:
    words = slug.replace("-", " ").replace("_", " ").split()
    text = " ".join(words)
    return text[:1].upper() + text[1:] if text else slug


ID_BLOCK = 1000


def next_number(records: list[Record], prefix: str, block: int = 0) -> int:
    """1 + the highest numeric suffix among docket_ids starting with `prefix`,
    within this machine's block. Block k owns k*1000+1 to k*1000+999, so two
    clones that write without pulling cannot allocate the same id."""
    first, end = block * ID_BLOCK, (block + 1) * ID_BLOCK
    pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    highest = first
    for record in records:
        did = record.docket_id
        if did is None:
            continue
        match = pattern.match(did)
        if match and first <= int(match.group(1)) < end:
            highest = max(highest, int(match.group(1)))
    if highest + 1 >= end:
        raise DocketError(f"id block {block} is full for {prefix}")
    return highest + 1


def repo_settings(repo: Path) -> dict:
    """The repo's .docket.toml as a dict, empty when there is none."""
    toml_path = repo / ".docket.toml"
    if not toml_path.is_file():
        return {}
    try:
        return tomllib.loads(toml_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise DocketError(f"{toml_path} is not valid TOML: {exc}") from exc


def project_id(repo: Path) -> str:
    """`project_id` from the repo's .docket.toml, else the directory name."""
    value = repo_settings(repo).get("project_id")
    return str(value) if value else repo.name


def is_container(repo: Path) -> bool:
    """`container = true` marks a directory that holds other repos and is not
    one itself, like QuadisPD. It is registered so its records have a project
    to belong to, but it has no wiring of its own to be missing: reporting the
    same expected gaps on every run is noise that trains the eye to skip the
    report."""
    return repo_settings(repo).get("container") is True


def resolve_repo(cfg: Config, name: str) -> Path:
    repo = cfg.projects / name
    if not repo.is_dir():
        raise DocketError(f"repo not found under {cfg.projects}: {name}")
    return repo


def is_path_arg(arg: str) -> bool:
    """Whether a project argument is a path (against the current directory)
    rather than a name under the projects root."""
    return arg in (".", "..") or "/" in arg or os.sep in arg


def enclosing_repo(cfg: Config, path: Path) -> Path | None:
    """The nearest directory at or above `path`, below the projects root, that
    is a git repo or carries a .docket.toml; None when there is none."""
    root = cfg.projects.expanduser().resolve()
    resolved = path.resolve()
    for candidate in (resolved, *resolved.parents):
        if candidate == root or not candidate.is_relative_to(root):
            break
        if gitinfo.has_git(candidate) or (candidate / ".docket.toml").is_file():
            return candidate
    return None


def dir_in_projects(cfg: Config, arg: str) -> Path:
    """A path argument as a directory strictly below the projects root."""
    path = Path(arg).expanduser().resolve()
    root = cfg.projects.expanduser().resolve()
    if not path.is_dir():
        raise DocketError(f"not a directory: {path}")
    if path == root:
        raise DocketError(f"{path} is the projects root itself, not a project")
    if not path.is_relative_to(root):
        raise DocketError(f"{path} is not under the projects root {root}")
    return path
