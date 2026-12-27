"""Configuration: roots, dashboard target, branch patterns, and the write guard."""

from __future__ import annotations

import fnmatch
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_CONFIG = Path("~/.docket/config.toml")
ROOT_KEYS = ("projects", "context", "personal")


class DocketError(Exception):
    """A user-facing failure. The CLI prints the message and exits 2."""

    exit_code = 2


class Refused(DocketError):
    """The record's state does not allow the change; nothing was written. Exit 1."""

    exit_code = 1


@dataclass(frozen=True)
class DashConfig:
    """Tunable thresholds for the Blocking callout. Days are strict `>` limits."""

    unpushed_days: int = 3
    stale_days: int = 7
    max_blocking: int = 5
    max_idle: int = 5


@dataclass(frozen=True)
class RecallConfig:
    """[recall]: the embedding model for semantic recall, the BM25 share of its
    ranking, and [recall.aliases] (short form -> phrase), expanded both ways by
    lexical recall."""

    aliases: tuple[tuple[str, str], ...] = ()
    embed_model: str = "embeddinggemma"
    lexical_weight: float = 0.0


HOUSEKEEPING = ("AGENTS.md", "CLAUDE.md", ".docket.toml", ".gitignore")


@dataclass(frozen=True)
class HqConfig:
    """[hq]: the two files `docket hq` reads, the page it writes and the models
    that summarise. None means the default, which hq derives from the roots.
    A commit whose changed files all match `ignore_paths` is not work."""

    areas: Path | None = None
    schedule: Path | None = None
    output: Path | None = None
    lab_model: str = ""
    local_model: str = ""
    ignore_paths: tuple[str, ...] = HOUSEKEEPING
    todo: str = "Todo.md"  # relative to the personal vault


@dataclass(frozen=True)
class ModelsConfig:
    """[models]: `<provider>/<model>` for each side. [hq] lab_model and
    local_model override these for hq's lab and local summaries."""

    cloud: str = "openrouter/google/gemma-4-31b-it"
    local: str = "ollama/gemma4:12b-mlx"


@dataclass(frozen=True)
class PrivacyConfig:
    """[privacy]: whether personal areas may use the cloud model, and the
    personal-vault globs whose text never may."""

    personal: str = "local"
    local_only: tuple[str, ...] = ("Private/**", "Journal/**")


@dataclass(frozen=True)
class IdentityConfig:
    """[identity]: which machine role wrote a record, and whether a human was there.

    `device` is a ROLE — mac, cnslab, hermes — never a hostname. A hostname stops
    being comparable the moment the machine is replaced or renamed, and the
    question a record has to answer two years later is which role wrote it, not
    what that laptop happened to be called.

    No `[identity]` table means neither field is written. A machine that has not
    been told its role does not get to claim one, and a stamped-on default would
    be indistinguishable from a real answer.
    """

    device: str = ""
    attended: bool = True
    id_block: int = 0  # which thousand this machine numbers its records in

    @property
    def present(self) -> bool:
        return bool(self.device)

    def resolve(self, unattended: bool = False) -> bool:
        """Whether a human was there this run. `--unattended` always wins: a
        scheduled writer must be able to say so on a machine configured
        attended, and nothing may claim attendance on its behalf."""
        return False if unattended else self.attended

    def fields(self, unattended: bool = False) -> dict:
        """The two frontmatter fields, or nothing at all when unconfigured."""
        if not self.present:
            return {}
        return {"device": self.device, "attended": self.resolve(unattended)}

    def trailers(self, unattended: bool = False) -> str:
        """Git commit trailers. Trailers, not author identity: authorship stays
        the user's, while `git log --grep="Attended: false"` still finds every
        commit no human stood behind."""
        return (
            f"Device: {self.device}\n"
            f"Attended: {'true' if self.resolve(unattended) else 'false'}"
        )


@dataclass(frozen=True)
class Config:
    path: Path
    roots: dict[str, Path]
    dashboard: Path
    branches: tuple[tuple[str, str], ...]
    dash: DashConfig = DashConfig()
    recall: RecallConfig = RecallConfig()
    identity: IdentityConfig = IdentityConfig()
    hq: HqConfig = HqConfig()
    models: ModelsConfig = ModelsConfig()
    privacy: PrivacyConfig = PrivacyConfig()

    @property
    def projects(self) -> Path:
        return self.roots["projects"]

    @property
    def context(self) -> Path:
        return self.roots["context"]

    @property
    def personal(self) -> Path:
        return self.roots["personal"]

    def branch_match(self, branch: str) -> tuple[str, str] | None:
        """(pattern, kind) of the first matching [branches] entry, else None.
        First match wins; the user orders patterns most-specific first.
        """
        for pattern, kind in self.branches:
            if fnmatch.fnmatchcase(branch, pattern):
                return pattern, kind
        return None

    def branch_kind(self, branch: str) -> str | None:
        match = self.branch_match(branch)
        return None if match is None else match[1]

    def assert_inside_roots(self, target: Path) -> None:
        """Refuse any write that would land outside the three configured roots."""
        resolved = _resolve(target)
        for root in self.roots.values():
            if resolved.is_relative_to(_resolve(root)):
                return
        raise DocketError(f"refusing to write outside configured roots: {target}")


def _resolve(path: Path) -> Path:
    # resolve() follows symlinks (OneDrive folders are often symlinked) but the
    # final component may not exist yet, which strict=False tolerates.
    return path.expanduser().resolve(strict=False)


def config_path(explicit: str | Path | None = None) -> Path:
    raw = explicit or os.environ.get("DOCKET_CONFIG") or DEFAULT_CONFIG
    return Path(raw).expanduser()


def load_config(explicit: str | Path | None = None) -> Config:
    path = config_path(explicit)
    if not path.is_file():
        raise DocketError(f"config not found: {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise DocketError(f"config is not valid TOML ({path}): {exc}") from exc

    roots_raw = data.get("roots") or {}
    missing = [key for key in ROOT_KEYS if key not in roots_raw]
    if missing:
        raise DocketError(f"config [roots] missing: {', '.join(missing)}")
    roots = {key: Path(str(value)).expanduser() for key, value in roots_raw.items()}

    target = (data.get("dashboard") or {}).get("target")
    dashboard = (
        Path(str(target)).expanduser() if target else roots["personal"] / "Dashboard.md"
    )

    branches_raw = data.get("branches") or {}
    branches = tuple((str(k), str(v)) for k, v in branches_raw.items())

    return Config(
        path=path,
        roots=roots,
        dashboard=dashboard,
        branches=branches,
        dash=_dash_config(data.get("dash") or {}),
        recall=_recall_config(data.get("recall") or {}),
        identity=_identity_config(data.get("identity")),
        hq=_hq_config(data.get("hq") or {}),
        models=_models_config(data.get("models") or {}),
        privacy=_privacy_config(data.get("privacy") or {}),
    )


def _models_config(raw: dict) -> ModelsConfig:
    values = {}
    for key in ("cloud", "local"):
        value = raw.get(key, getattr(ModelsConfig, key))
        if not isinstance(value, str) or not value.strip():
            raise DocketError(f"config [models] {key} must be a model name")
        values[key] = value.strip()
    return ModelsConfig(**values)


def _privacy_config(raw: dict) -> PrivacyConfig:
    personal = raw.get("personal", PrivacyConfig.personal)
    if personal not in ("local", "cloud"):
        raise DocketError('config [privacy] personal must be "local" or "cloud"')
    globs = raw.get("local_only", list(PrivacyConfig.local_only))
    if not isinstance(globs, list) or not all(
        isinstance(g, str) and g.strip() for g in globs
    ):
        raise DocketError("config [privacy] local_only must be a list of globs")
    return PrivacyConfig(personal, tuple(g.strip() for g in globs))


def _hq_config(raw: dict) -> HqConfig:
    values = {}
    for key in ("areas", "schedule", "output"):
        value = raw.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or not value.strip():
            raise DocketError(f"config [hq] {key} must be a path")
        values[key] = Path(value).expanduser()
    for key in ("lab_model", "local_model"):
        value = raw.get(key, "")
        if not isinstance(value, str):
            raise DocketError(f"config [hq] {key} must be a model name")
        values[key] = value.strip()
    todo = raw.get("todo", HqConfig.todo)
    if not isinstance(todo, str) or not todo.strip():
        raise DocketError("config [hq] todo must be a path")
    values["todo"] = todo.strip()
    paths = raw.get("ignore_paths", list(HOUSEKEEPING))
    if not isinstance(paths, list) or not all(
        isinstance(g, str) and g.strip() for g in paths
    ):
        raise DocketError("config [hq] ignore_paths must be a list of patterns")
    values["ignore_paths"] = tuple(g.strip() for g in paths)
    return HqConfig(**values)


def _identity_config(raw: dict | None) -> IdentityConfig:
    """Absent table -> an empty identity, which writes no fields at all.

    `device` is required when the table exists: there is no sensible default.
    Falling back to the hostname would silently reintroduce exactly the value
    the role is there to replace.
    """
    if not raw:
        return IdentityConfig()
    device = raw.get("device")
    if not isinstance(device, str) or not device.strip():
        raise DocketError(
            "config [identity] device must be a non-empty role string — "
            "mac, cnslab, hermes. A role, never a hostname: a hostname stops "
            "being comparable the moment the machine is replaced."
        )
    attended = raw.get("attended", True)
    if not isinstance(attended, bool):
        raise DocketError("config [identity] attended must be true or false")
    block = raw.get("id_block", 0)
    if isinstance(block, bool) or not isinstance(block, int) or not 0 <= block <= 9:
        raise DocketError("config [identity] id_block must be a whole number 0 to 9")
    return IdentityConfig(device=device.strip(), attended=attended, id_block=block)


def _recall_config(raw: dict) -> RecallConfig:
    aliases_raw = raw.get("aliases") or {}
    if not isinstance(aliases_raw, dict):
        raise DocketError("config [recall.aliases] must be a table of short = phrase")
    aliases = []
    for short, phrase in aliases_raw.items():
        if not isinstance(phrase, str) or not phrase.strip() or not str(short).strip():
            raise DocketError(
                f"config [recall.aliases] {short!r} must map to a non-empty string"
            )
        aliases.append((str(short).strip(), phrase.strip()))
    model = raw.get("embed_model", RecallConfig.embed_model)
    if not isinstance(model, str) or not model.strip():
        raise DocketError("config [recall] embed_model must be a non-empty string")
    weight = raw.get("lexical_weight", RecallConfig.lexical_weight)
    if (
        isinstance(weight, bool)
        or not isinstance(weight, int | float)
        or not 0 <= weight <= 1
    ):
        raise DocketError("config [recall] lexical_weight must be between 0 and 1")
    return RecallConfig(
        aliases=tuple(aliases),
        embed_model=model.strip(),
        lexical_weight=float(weight),
    )


def _dash_config(raw: dict) -> DashConfig:
    values = {}
    for key, default in (
        ("unpushed_days", DashConfig.unpushed_days),
        ("stale_days", DashConfig.stale_days),
        ("max_blocking", DashConfig.max_blocking),
        ("max_idle", DashConfig.max_idle),
    ):
        value = raw.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise DocketError(f"config [dash] {key} must be a non-negative integer")
        values[key] = value
    return DashConfig(**values)


BRANCH_FALLBACK = "*"
_TABLE = re.compile(r"^\s*\[")
_ENTRY = re.compile(r'^\s*(?:"([^"]*)"|([A-Za-z0-9_.*/\[\]-]+))\s*=')


def _entry_key(line: str) -> str | None:
    """The key a [branches] entry line defines, quoted or bare, else None."""
    match = _ENTRY.match(line)
    if match is None:
        return None
    return match.group(1) if match.group(1) is not None else match.group(2)


def _strip_trailing_blank(lines: list[str]) -> list[str]:
    end = len(lines)
    while end and not lines[end - 1].strip():
        end -= 1
    return lines[:end]


def insert_branch_pattern(text: str, pattern: str, kind: str = "idea") -> str | None:
    """Config text with `pattern` added to [branches], or None if it is already
    there. The entry goes immediately before the "*" fallback — and before the
    comment block attached to it — so a specific pattern still wins the
    first-match-wins lookup. Every other byte of the file is preserved, which
    matters because the table is commented and tomllib cannot round-trip it.
    """
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.replace("\r\n", "\n").split("\n")
    entry = f'"{pattern}"'

    start = next(
        (i for i, line in enumerate(lines) if line.strip() == "[branches]"), None
    )
    if start is None:
        block = ["", "[branches]", f'{entry} = "{kind}"']
        return newline.join([*_strip_trailing_blank(lines), *block, ""])

    end = len(lines)
    for idx in range(start + 1, len(lines)):
        if _TABLE.match(lines[idx]):
            end = idx
            break

    width = len(entry)
    fallback = None
    for idx in range(start + 1, end):
        key = _entry_key(lines[idx])
        if key is None:
            continue
        if key == pattern:
            return None
        width = max(width, len(f'"{key}"'))
        if key == BRANCH_FALLBACK and fallback is None:
            fallback = idx

    at = end
    if fallback is not None:
        at = fallback
        while at > start + 1 and lines[at - 1].lstrip().startswith("#"):
            at -= 1
    while at > start + 1 and not lines[at - 1].strip():
        at -= 1

    lines.insert(at, f'{entry:<{width}} = "{kind}"')
    return newline.join(lines)
