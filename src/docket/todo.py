"""The to-do scratch pad: the checkbox lines of the configured to-do file and of
personal notes with `kind: todo`.

Reading writes nothing. `append` is the one write docket makes into the personal
vault: it adds one line at the end of the configured file and changes nothing
else. Notes under Private/ or Journal/ are never read or written."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

from docket import frontmatter as fm
from docket.config import Config, DocketError, Refused
from docket.hq import NOTE_SKIP_DIRS
from docket.hqweek import _DUE, _FENCE, _OPEN
from docket.notes import hidden, ignore_patterns, iter_markdown, to_date

TODO_KIND = "todo"
GENERAL = "General"
PRIVATE_DIRS = frozenset({"private", "journal"})

_TAG = re.compile(r"(?<!\S)#(?=[\w./-]*[^\W\d_])(\w(?:[\w./-]*[\w/-])?)")
_EFFORT = re.compile(r"(?<!\S)~(\d+(?:\.\d+)?)([mh])(?!\w)", re.I)
_BAD_DUE = re.compile(r"(?:\bdue\b\s*::?|📅)\s*([^\s)\]]*)", re.I)
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}")
_CHECKBOX = re.compile(r"^\s*(?:[-*+]\s*)?\[[ xX]?\]")


@dataclass(frozen=True)
class Todo:
    text: str
    tags: tuple[str, ...]
    area: str
    due: str | None
    overdue: bool
    effort_min: int | None
    note: str
    line: int
    path: str
    bad_due: str | None = None

    def as_json(self) -> dict:
        found = asdict(self)
        del found["bad_due"]
        found["tags"] = list(self.tags)
        return found


def _key(name: str) -> str:
    """`#Music-Prod` names the area "Music Prod"."""
    return re.sub(r"[\W_]+", "", name.casefold())


def _minutes(number: str, unit: str) -> int:
    return round(float(number) * (60 if unit.lower() == "h" else 1))


def parse_line(
    raw: str, areas: dict[str, str], now: dt.date, note: Path, number: int
) -> Todo | None:
    """One open to-do, or None when the line is not an unchecked box."""
    match = _OPEN.match(raw)
    if not match:
        return None
    text = match.group(1).strip()
    due, bad = None, None
    if found := _DUE.search(text):
        due = to_date(found.group(1))
        if due:
            text = f"{text[: found.start()]} {text[found.end() :]}"
        else:
            bad = found.group(1)
    elif found := _BAD_DUE.search(text):
        bad = found.group(1)
    effort = None
    if found := _EFFORT.search(text):
        effort = _minutes(*found.groups())
        text = _EFFORT.sub(" ", text)
    tags = tuple(_TAG.findall(text))
    text = " ".join(_TAG.sub(" ", text).split())
    area = next((areas[_key(t)] for t in tags if _key(t) in areas), GENERAL)
    return Todo(
        text=text or match.group(1).strip(),
        tags=tags,
        area=area,
        due=due.isoformat() if due else None,
        overdue=bool(due and due < now),
        effort_min=effort,
        note=note.stem,
        line=number,
        path=str(note),
        bad_due=bad,
    )


def _private(parts: Iterable[str]) -> bool:
    return any(p.casefold() in PRIVATE_DIRS for p in parts)


def _readable(path: Path, root: Path) -> bool:
    """Neither the path nor what it links to is under Private/ or Journal/, or
    outside the personal vault."""
    real, top = path.resolve(), root.resolve()
    if not real.is_relative_to(top):
        return False
    folders = [*path.relative_to(root).parts[:-1], *real.relative_to(top).parts[:-1]]
    return not _private(folders)


def target(cfg: Config) -> Path:
    """The configured to-do file. Refused unless it is a markdown file inside the
    personal vault and outside Private/ and Journal/."""
    root = cfg.personal.expanduser()
    path = root / cfg.hq.todo
    real, top = path.resolve(), root.resolve()
    if not real.is_relative_to(top):
        raise Refused(f"the to-do file must be inside the personal vault: {path}")
    named = Path(cfg.hq.todo).parts[:-1]
    if _private([*named, *real.relative_to(top).parts[:-1]]):
        raise Refused(f"the to-do file may not be under Private/ or Journal/: {path}")
    if path.suffix.lower() != ".md" or real.suffix.lower() != ".md":
        raise Refused(f"the to-do file must be a .md file: {path}")
    return path


def _lines(text: str) -> Iterable[tuple[int, str, bool]]:
    """(file line number, line, inside a code fence) of the text after its
    frontmatter."""
    lines = text.replace("\r\n", "\n").split("\n")
    try:
        _, body = fm.split(text)
    except fm.MalformedFrontmatter:
        body = text
    skipped = len(lines) - len(body.replace("\r\n", "\n").split("\n"))
    fenced = False
    for number, line in enumerate(lines[skipped:], skipped + 1):
        if _FENCE.match(line):
            fenced = not fenced
            yield number, line, True
        else:
            yield number, line, fenced


def _kind(text: str) -> str:
    try:
        fields, _ = fm.load(text)
    except fm.MalformedFrontmatter:
        return ""
    return str((fields or {}).get("kind") or "").strip().lower()


def load(cfg: Config, areas: Iterable[str], now: dt.date) -> list[Todo]:
    """Every open to-do, in `ordered` order. `areas` are the names of areas.yaml."""
    root = cfg.personal.expanduser()
    if not root.is_dir():
        return []
    try:
        pad = target(cfg)
    except Refused:
        pad = None
    paths = iter_markdown(root)
    if pad and pad.is_file() and pad not in paths:
        paths.append(pad)
    names = {_key(name): name for name in areas}
    patterns = ignore_patterns(root)
    found: list[Todo] = []
    seen: set[Path] = set()
    for path in paths:
        if not path.is_file() or not _readable(path, root):
            continue
        real = path.resolve()
        is_pad = pad is not None and real == pad.resolve()
        folders = path.relative_to(root).parts[:-1]
        if real in seen or (not is_pad and set(folders) & set(NOTE_SKIP_DIRS)):
            continue
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        if hidden(path, root, text, patterns):
            continue
        if not is_pad and _kind(text) != TODO_KIND:
            continue
        seen.add(real)
        for number, line, fenced in _lines(text):
            if not fenced and (item := parse_line(line, names, now, path, number)):
                found.append(item)
    return ordered(found)


def ordered(items: list[Todo]) -> list[Todo]:
    """Overdue first, then dated by date, then undated with a known effort,
    shortest first, then the rest."""

    def rank(item: Todo) -> tuple:
        if item.due:
            group, value = (0 if item.overdue else 1), item.due
        elif item.effort_min is not None:
            group, value = 2, f"{item.effort_min:09}"
        else:
            group, value = 3, ""
        return (group, value, item.note, item.line)

    return sorted(items, key=rank)


def format_line(
    text: str,
    *,
    due: str | None,
    open_ended: bool,
    tags: Iterable[str] = (),
    effort: str | None = None,
) -> str:
    """The validated line `docket todo add` appends."""
    if (due is None) != open_ended:
        raise DocketError(
            "give exactly one of --due YYYY-MM-DD or --open (no date). Nothing written."
        )
    if text.strip() and text.splitlines() != [text]:
        raise DocketError("the text must be one line. Nothing written.")
    text = text.strip()
    if not text:
        raise DocketError("the text is empty. Nothing written.")
    if _CHECKBOX.match(text):
        raise DocketError("give the text without a checkbox. Nothing written.")
    if _DUE.search(text) or _BAD_DUE.search(text):
        raise DocketError(
            "the text holds a due date; pass it with --due. Nothing written."
        )
    parts = ["- [ ]", text]
    for tag in tags:
        slug = re.sub(r"[^\w./-]+", "-", tag.strip().lstrip("#")).strip("-.")
        if not _TAG.fullmatch(f"#{slug}"):
            raise DocketError(f"bad tag: {tag!r}. Nothing written.")
        parts.append(f"#{slug}")
    if effort is not None:
        value = effort.strip().lstrip("~").lower()
        match = re.fullmatch(r"(\d+(?:\.\d+)?)([mh])", value)
        if not match or _minutes(*match.groups()) <= 0:
            raise DocketError(
                f"bad effort: {effort!r} (use 15m, 1h or 1.5h). Nothing written."
            )
        parts.append(f"~{value}")
    if due is not None:
        if not _ISO.fullmatch(due) or to_date(due) is None:
            raise DocketError(f"bad due date: {due!r} (YYYY-MM-DD). Nothing written.")
        parts.append(f"due:{due}")
    return " ".join(parts)


def append(cfg: Config, line: str, *, dry_run: bool = False) -> None:
    """Add `line` at the end of the to-do file, creating the file if missing."""
    path = target(cfg)
    if not cfg.personal.expanduser().is_dir():
        raise DocketError(f"personal vault not found: {cfg.personal}")
    held = path.read_bytes() if path.is_file() else b""
    open_fence = False
    for _, text, _fenced in _lines(held.decode("utf-8", errors="replace")):
        if _FENCE.match(text):
            open_fence = not open_fence
    if open_fence:
        raise Refused(f"{path} ends inside a code block; close it first.")
    if dry_run:
        return
    newline = b"\r\n" if b"\r\n" in held else b"\n"
    lead = newline if held and not held.endswith(b"\n") else b""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "ab") as handle:
        handle.write(lead + line.encode("utf-8") + newline)
