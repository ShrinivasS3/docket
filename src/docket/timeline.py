"""The `timeline` of `docket hq --json`: every dated piece of open work, from
pending deadlines, open gates and focus roles with an end date.

A start is the `start` field, else the date of the first context commit that
added the entry, else nothing. Git is only read."""

from __future__ import annotations

import datetime as dt

from docket import hq
from docket.commands.dash import (
    DEADLINE_TYPES,
    DEADLINES_FILE,
    deadline_entries,
    deadline_label,
    deadline_status,
    load_deadlines,
)
from docket.config import Config, DocketError
from docket.gitinfo import run_git
from docket.notes import Record, overdue_gate, to_date


def _added(cfg: Config) -> dict[str, dt.date]:
    """Venue -> date of the first commit whose deadlines.yaml listed it. Reads
    every committed version of the file once; call once per run."""
    try:
        log = run_git(
            cfg.context, "log", "--reverse", "--format=%H %cs", "--", DEADLINES_FILE
        )
    except DocketError:
        return {}  # no repository, or no commit yet
    found: dict[str, dt.date] = {}
    for line in log.split("\n"):
        if not line:
            continue
        sha, day = line.split()
        try:
            text = run_git(cfg.context, "show", f"{sha}:./{DEADLINES_FILE}")
            entries = deadline_entries(text, DEADLINES_FILE)
        except DocketError:
            continue  # the commit removed the file, or left it unreadable
        for entry in entries:
            found.setdefault(deadline_label(entry), dt.date.fromisoformat(day))
    return found


def _record_added(cfg: Config, record: Record) -> dt.date | None:
    try:
        log = run_git(
            cfg.context,
            "log",
            "--diff-filter=A",
            "--format=%cs",
            "--",
            record.path.relative_to(cfg.context).as_posix(),
        )
    except DocketError:
        return None
    days = log.split()
    return dt.date.fromisoformat(days[-1]) if days else None


def _item(
    *,
    title: str,
    kind: str,
    due: dt.date | None,
    now: dt.date,
    start: dt.date | None,
    source: str,
    id: str | None = None,
    type: str = "other",
    course: str | None = None,
    project: str | None = None,
) -> dict:
    return {
        "id": id,
        "title": title,
        "kind": kind,
        "type": type,
        "course": course,
        "project": project,
        "start": start.isoformat() if start else None,
        "due": due.isoformat() if due else None,
        "start_source": source,
        "overdue": bool(due and due < now),
    }


def _start(field: object, added: dt.date | None) -> tuple[dt.date | None, str]:
    if when := to_date(field):
        return when, "field"
    return (added, "git") if added else (None, "none")


def _deadlines(cfg: Config, now: dt.date) -> list[dict]:
    added = None
    found = []
    for entry in load_deadlines(cfg):
        label = deadline_label(entry)
        if deadline_status(entry, label) != "pending":
            continue
        if added is None and not to_date(entry.get("start")):
            added = _added(cfg)
        start, source = _start(entry.get("start"), (added or {}).get(label))
        projects = entry.get("for") or []
        projects = projects if isinstance(projects, list) else [projects]
        unconfirmed = " (unconfirmed)" if entry.get("confirmed") is False else ""
        found.append(
            _item(
                title=label + unconfirmed,
                kind="deadline",
                type=str(entry.get("type") or DEADLINE_TYPES[0]),
                course=str(entry["course"]) if entry.get("course") else None,
                project=str(projects[0]) if projects else None,
                due=to_date(entry.get("date")),
                start=start,
                source=source,
                now=now,
            )
        )
    return found


def _gates(cfg: Config, records: list[Record], now: dt.date) -> list[dict]:
    """Records with a gate_date that are still open, or overdue."""
    found = []
    for record in records:
        due = to_date(record.fields.get("gate_date"))
        if not due or not (hq._open_gate(record) or overdue_gate(record, now)):
            continue
        field = record.fields.get("start")
        added = None if to_date(field) else _record_added(cfg, record)
        start, source = _start(field, added)
        found.append(
            _item(
                id=record.docket_id or record.path.stem,
                title=record.title,
                kind="gate",
                type="deadline",
                project=record.project or None,
                due=due,
                start=start,
                source=source,
                now=now,
            )
        )
    return found


def _focus(view: dict, now: dt.date) -> list[dict]:
    """Held roles with an end date. The start is the day the history says the
    project was last set."""
    found = []
    for role in ("primary", "secondary"):
        held = view[role]
        if not held["until"]:
            continue
        wanted = f" · {held['project']} set as "
        days = [to_date(line[:10]) for line in view["history"] if wanted in line]
        start, source = _start(days[-1] if days else None, None)
        found.append(
            _item(
                id=f"focus-{role}",
                title=f"{role} focus: {held['project']}",
                kind="focus",
                project=held["project"],
                due=to_date(held["until"]),
                start=start,
                source=source,
                now=now,
            )
        )
    return found


def build(cfg: Config, records: list[Record], focus: dict, now: dt.date) -> list[dict]:
    """In due order, undated last. `focus` is what docket focus holds now."""
    items = _deadlines(cfg, now) + _gates(cfg, records, now) + _focus(focus, now)
    return sorted(items, key=lambda i: (i["due"] or "9999", i["title"]))
