"""The dated half of `docket hq`: what waits on you, this week, and upcoming.

Reads schedule.yaml, LabHQ deadlines.yaml, open records and the PI meeting notes.
A week is Monday to Sunday. No write, no model call, no stdin.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

from docket import frontmatter as fm
from docket import hq
from docket.commands.brief import waiting_hub
from docket.commands.dash import deadline_status, load_deadlines
from docket.config import DocketError
from docket.notes import to_date

UPCOMING_DAYS = 30
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
EVIDENCE = ("event", "commit", "record", "note")
PI_KIND = "pi-meeting"
ACTIONS_HEADING = "Actions"

_HEADING = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t#]*$")
_FENCE = re.compile(r"^[ \t]*(```|~~~)")
_OPEN = re.compile(r"^\s*[-*+] \[ \]\s+(.+)$")
_DUE = re.compile(r"[(\[]?(?:\bdue\b\s*:{0,2}\s*|📅\s*)(\d{4}-\d{2}-\d{2})[)\]]?", re.I)


@dataclass(frozen=True)
class Habit:
    area: str
    every: str
    day: int  # 0 is Monday
    weeks: tuple[int, ...] = ()  # weeks of the month
    slot: str = ""
    done_when: str = "event"
    pattern: str = ""  # done_when: {note: <glob or #tag>}


@dataclass(frozen=True)
class Schedule:
    term_start: dt.date | None = None
    exams: tuple[tuple[dt.date, dt.date], ...] = ()
    habits: tuple[Habit, ...] = ()
    actions_heading: str = ACTIONS_HEADING


def _mapping(value: object, keys: tuple[str, ...], where: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise DocketError(f"{where} must be a mapping")
    unknown = sorted(str(k) for k in set(value) - set(keys))
    if unknown:
        raise DocketError(f"{where}: unknown key {', '.join(unknown)}")
    return value


def _date(value: object, where: str) -> dt.date:
    found = to_date(value)
    if found is None:
        raise DocketError(f"{where} must be a date, YYYY-MM-DD")
    return found


def _exam(value: object, where: str) -> tuple[dt.date, dt.date]:
    if isinstance(value, dict):
        entry = _mapping(value, ("start", "end"), where)
        value = [entry.get("start"), entry.get("end")]
    if not isinstance(value, list) or len(value) != 2:
        raise DocketError(f"{where} must be {{start, end}} or [start, end]")
    start, end = (_date(v, where) for v in value)
    if end < start:
        raise DocketError(f"{where} ends before it starts")
    return start, end


def _habit(value: object, where: str) -> Habit:
    entry = _mapping(
        value, ("area", "every", "weeks", "day", "slot", "done_when"), where
    )
    area = str(entry.get("area") or "").strip()
    if not area:
        raise DocketError(f"{where} has no area")
    if entry.get("every") not in ("week", "month"):
        raise DocketError(f"{where}: every must be week or month")
    day = str(entry.get("day") or "").strip().lower()[:3]
    if day not in DAYS:
        raise DocketError(f"{where}: day must be a weekday name")
    weeks = entry.get("weeks")
    weeks = [] if weeks is None else weeks if isinstance(weeks, list) else [weeks]
    if not all(type(w) is int and 1 <= w <= 5 for w in weeks):
        raise DocketError(f"{where}: weeks must be week-of-month numbers, 1 to 5")
    done = entry.get("done_when") or "event"
    pattern = ""
    if isinstance(done, dict):
        pattern = str(_mapping(done, ("note",), f"{where}: done_when").get("note", ""))
        done = "note"
    if done not in EVIDENCE:
        raise DocketError(
            f"{where}: done_when must be {', '.join(EVIDENCE)} or {{note: <pattern>}}"
        )
    return Habit(
        area=area,
        every=entry["every"],
        day=DAYS.index(day),
        weeks=tuple(weeks),
        slot=str(entry.get("slot") or ""),
        done_when=done,
        pattern=pattern.strip(),
    )


def parse_schedule(data: object, where: str) -> Schedule:
    top = _mapping(data, ("term", "habits", "reviews", "pi_meeting"), where)
    term = _mapping(top.get("term"), ("start", "end", "exams"), f"{where}: term")
    meeting = _mapping(
        top.get("pi_meeting"),
        ("note_template", "actions_heading"),
        f"{where}: pi_meeting",
    )
    start = term.get("start")
    heading = str(meeting.get("actions_heading") or ACTIONS_HEADING)
    return Schedule(
        term_start=None if start is None else _date(start, f"{where}: term start"),
        exams=tuple(
            _exam(e, f"{where}: exam {n}")
            for n, e in enumerate(term.get("exams") or [], 1)
        ),
        habits=tuple(
            _habit(h, f"{where}: habit {n}")
            for n, h in enumerate(top.get("habits") or [], 1)
        ),
        actions_heading=heading.lstrip("# ").strip(),
    )


def week_of(now: dt.date) -> tuple[dt.date, dt.date]:
    start = now - dt.timedelta(days=now.weekday())
    return start, start + dt.timedelta(days=6)


def _month_of(now: dt.date) -> tuple[dt.date, dt.date]:
    start = now.replace(day=1)
    following = (start + dt.timedelta(days=32)).replace(day=1)
    return start, following - dt.timedelta(days=1)


def open_actions(body: str, heading: str) -> list[str]:
    """Unchecked items under `heading`, up to the next heading of its level."""
    found: list[str] = []
    level, fenced = 0, False
    for line in body.split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        match = _HEADING.match(line)
        if match:
            depth = len(match.group(1))
            if match.group(2).strip().lower() == heading.lower():
                level = depth
            elif depth <= level:
                level = 0
        elif level and (item := _OPEN.match(line)):
            found.append(item.group(1).strip())
    return found


def _actions(sources: hq.Sources, heading: str, now: dt.date) -> list[dict]:
    found = []
    for note in sources.notes:
        if note.kind != PI_KIND:
            continue
        for text in open_actions(note.body, heading):
            match = _DUE.search(text)
            due = to_date(match.group(1)) if match else None
            if due:
                text = " ".join((text[: match.start()] + text[match.end() :]).split())
            found.append(
                {
                    "text": text,
                    "due": due.isoformat() if due else None,
                    "overdue": bool(due and due < now),
                    "note": note.path.stem,
                    "path": str(note.path),
                }
            )
    found.sort(key=lambda a: (a["due"] or "9999", a["note"], a["text"]))
    return found


def _done(habit: Habit, area: hq.Area, sources: hq.Sources, span, now) -> bool:
    if habit.pattern:
        wanted = hq.Area(area.name, area.kind, area.hub, notes=(habit.pattern,))
        dates = {d for n in hq.matching_notes(wanted, sources) for d in n.dates}
    else:
        evidence = sources.evidence[area.name]
        kinds = evidence if habit.done_when == "event" else [habit.done_when]
        dates = set().union(*(evidence[k] for k in kinds))
    return any(span[0] <= d <= min(span[1], now) for d in dates)


def _habits(
    schedule: Schedule,
    areas: list[hq.Area],
    sources: hq.Sources,
    now: dt.date,
    exam_week: bool,
) -> tuple[list[dict], list[str]]:
    by_name = {a.name: a for a in areas}
    start, _ = week_of(now)
    found, warnings = [], []
    for habit in schedule.habits:
        area = by_name.get(habit.area)
        if area is None:
            warnings.append(f"habit names an unknown area: {habit.area}")
            continue
        if exam_week and area.kind == "hobby":
            continue
        day = start + dt.timedelta(days=habit.day)
        if habit.weeks and (day.day - 1) // 7 + 1 not in habit.weeks:
            continue
        monthly = habit.every == "month" and not habit.weeks
        span = _month_of(now) if monthly else week_of(now)
        found.append(
            {
                "area": area.name,
                "when": "this month" if monthly else day.isoformat(),
                "slot": habit.slot,
                "done": _done(habit, area, sources, span, now),
            }
        )
    found.sort(key=lambda h: (h["done"], h["when"], h["area"]))
    return found, warnings


def _deadlines(sources: hq.Sources) -> list[tuple[dt.date | None, str]]:
    found = []
    for entry in load_deadlines(sources.cfg):
        venue = str(entry.get("venue") or entry.get("name") or "?")
        if deadline_status(entry, venue) == "pending":
            if entry.get("confirmed") is False:
                venue += " (unconfirmed)"
            found.append((to_date(entry.get("date")), venue))
    return found


def _dated(sources: hq.Sources, schedule: Schedule) -> list[tuple]:
    """(date or None, kind, text) of every deadline, term start and exam."""
    items = [(when, "deadline", text) for when, text in _deadlines(sources)]
    if schedule.term_start:
        items.append((schedule.term_start, "term", "Term starts"))
    items += [(a, "exam", f"Exams to {b.isoformat()}") for a, b in schedule.exams]
    return sorted(items, key=lambda i: (i[0] or dt.date.max, i[2]))


def _item(when: dt.date | None, kind: str, text: str, now: dt.date) -> dict:
    return {
        "date": when.isoformat() if when else None,
        "kind": kind,
        "text": text,
        "overdue": bool(when and when < now),
    }


def _waiting(sources: hq.Sources, now: dt.date) -> dict:
    """The same records `brief --hub` counts."""
    handoffs, questions, overdue = waiting_hub(sources.records, now)

    def row(record, **extra) -> dict:
        return {
            "id": record.docket_id or record.path.stem,
            "project": record.project,
            "title": record.title,
            "path": str(record.path),
            **extra,
        }

    return {
        "handoffs": [row(r, to=fm.get_field(r.fields, "to")) for r in handoffs],
        "questions": [row(r) for r in questions],
        "gates": [row(r, days=days) for days, r in overdue],
    }


def build_dated(
    sources: hq.Sources, areas: list[hq.Area], schedule: Schedule, now: dt.date
) -> dict:
    """The waiting, week and upcoming parts of the page. Call after hq.build,
    which fills sources.evidence."""
    start, end = week_of(now)
    exam_week = any(a <= end and b >= start for a, b in schedule.exams)
    habits, warnings = _habits(schedule, areas, sources, now, exam_week)
    this_week, upcoming = [], []
    for when, kind, text in _dated(sources, schedule):
        item = _item(when, kind, text, now)
        if when is None:
            upcoming.append(item)
        elif start <= when <= end or (kind == "deadline" and when < start):
            this_week.append(item)  # an open deadline never drops off when missed
        elif end < when <= now + dt.timedelta(days=UPCOMING_DAYS):
            upcoming.append(item)
    return {
        "waiting": _waiting(sources, now),
        "week": {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "exam_week": exam_week,
            "habits": habits,
            "actions": _actions(sources, schedule.actions_heading, now),
            "dates": this_week,
            "warnings": warnings,
        },
        "upcoming": upcoming,
    }
