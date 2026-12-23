"""Shared pieces for the conversation-layer writers: threads and chats."""

from __future__ import annotations

from pathlib import Path

from docket import frontmatter as fm
from docket.config import Config, DocketError
from docket.fsio import read_text, write_text
from docket.notes import Record, anchor_index


def one_line(value: str | None, flag: str, *, required: bool = True) -> str:
    text = " ".join((value or "").split())
    if required and not text:
        raise DocketError(f"{flag} is required and cannot be empty")
    return text


def anchor_name(cfg: Config, project: str) -> str:
    """The project anchor to link to. An existing anchor wins case-insensitively:
    on a case-insensitive disk `Testproj.md` cannot sit beside `TestProj.md`."""
    name = one_line(project, "--project")
    if name.startswith(".") or any(c in name for c in "/\\[]|#"):
        raise DocketError(f"--project {name!r} is not an anchor name")
    known = {stem.lower(): stem for stem in anchor_index(cfg.context)}
    return known.get(name.lower(), name)


def ensure_anchors(cfg: Config, names: list[str], *, dry_run: bool = False) -> None:
    """Create each missing anchor as an empty note. An existing one is never
    rewritten. Call before writing the record that links to them."""
    existing = anchor_index(cfg.context)
    for name in names:
        if name not in existing:
            write_text(cfg, cfg.context / f"{name}.md", "", dry_run=dry_run)


def provenance(harness: str = "", model: str = "", origin: str = "") -> dict:
    """Where a record came from; "" means unknown."""
    return {
        "harness": harness,
        "model": model,
        "origin": origin,
        "supersedes": "",
    }


def find_record(records: list[Record], docket_id: str, category: str) -> Record:
    wanted = docket_id.strip().lower()
    for record in records:
        if record.category == category and (record.docket_id or "").lower() == wanted:
            return record
    raise DocketError(f"no record in {category} with docket_id {docket_id}")


def read_input(path: str) -> str:
    """The text of a --file argument. Regular files only, so `-` or a pipe can
    never leave docket waiting on stdin."""
    source = Path(path).expanduser()
    if not source.is_file():
        raise DocketError(f"--file {path} is not a readable file")
    try:
        return read_text(source).replace("\r\n", "\n")
    except UnicodeDecodeError as exc:
        raise DocketError(f"--file {path} is not UTF-8 text") from exc


def link_fields(category: str, project: str) -> dict:
    return {"categories": fm.wikilink(category), "type": fm.wikilink(project)}
