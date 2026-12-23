"""Shared pieces for the conversation-layer writers: threads and chats."""

from __future__ import annotations

import fcntl
import hashlib
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from docket import frontmatter as fm
from docket.config import Config, DocketError, Refused
from docket.fsio import read_text, write_text
from docket.notes import Record, anchor_index, load_records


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


def origin_of(cfg: Config, path: Path, text: str) -> str:
    """`context:<file>@blob:<hash>`, the hash being what `git hash-object` gives
    for `text`. It needs no commit: `git log --find-object=<hash>` finds the
    commit once the vault has one."""
    data = text.encode("utf-8")
    blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    return f"context:{path.relative_to(cfg.context).as_posix()}@blob:{blob}"


@contextmanager
def locked(path: Path) -> Iterator[None]:
    """Hold an exclusive lock on a file or directory. A writer replaces a file,
    so a lock won on the old copy is dropped and taken again on the new one."""
    while True:
        fd = os.open(path, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            if os.fstat(fd).st_ino == os.stat(path).st_ino:
                yield
                return
        finally:
            os.close(fd)


def transition(
    cfg: Config,
    docket_id: str,
    category: str,
    *,
    before: str,
    after: str,
    updates: dict[str, str],
) -> str:
    """Move a record from status `before` to `after`, or refuse and change
    nothing. Locked, so of two callers only one can make the same move."""
    records, _ = load_records(cfg.context)
    path = find_record(records, docket_id, category).path
    with locked(path):
        records, _ = load_records(cfg.context)
        record = find_record(records, docket_id, category)
        if record.status != before:
            raise Refused(
                f"{record.docket_id} is {record.status or 'without a status'}, "
                f"not {before}; nothing changed"
            )
        ensure_anchors(cfg, [after])
        fm_text = fm.set_field(record.fm_text, "status", fm.wikilink(after))
        for key, value in updates.items():
            fm_text = fm.set_field(fm_text, key, value)
        write_text(cfg, path, record.with_frontmatter(fm_text))
    return f"{after.lower():<9}  {path.name}"
