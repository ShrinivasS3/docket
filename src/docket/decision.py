"""The newest decision of a project, shared by `docket state` and `docket brief`.

A decision is a verdict set on an idea, or the first bullet under `## Decisions`
of the newest chat record. Read-only.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

from docket import frontmatter as fm
from docket.commands.chat import sections
from docket.commands.inbox import age_key
from docket.notes import Record, to_date, verdict_pending

_BULLET = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(?:\[[ xX]\]\s+)?(.*\S)")
_EMPTY = {"none", "none yet", "n/a"}


@dataclass(frozen=True)
class Decision:
    date: dt.date
    id: str
    kind: str  # "verdict" or "chat"
    text: str
    dated: bool = True  # False: the verdict has no verdict_date of its own


def _verdict(record: Record) -> Decision | None:
    if record.category != "Ideas" or verdict_pending(record):
        return None
    when = to_date(record.fields.get("verdict_date"))
    dated = when is not None
    # most records predate verdict_date: fall back to the idea's own dates
    for key in ("last_commit", "created"):
        when = when or to_date(record.fields.get(key))
    if when is None:
        return None
    text = f"{fm.get_field(record.fields, 'verdict')}: {record.title}"
    return Decision(when, record.docket_id or record.path.stem, "verdict", text, dated)


def _chat(records: list[Record]) -> Decision | None:
    chats = sorted((r for r in records if r.category == "Chats"), key=age_key)
    if not chats:
        return None
    chat = chats[-1]
    when = to_date(chat.fields.get("created"))
    if when is None:
        return None
    for heading, lines in sections(chat.body):
        if heading != "Decisions":
            continue
        for line in lines:
            bullet = _BULLET.match(line)
            if bullet and bullet.group(1).rstrip(".").lower() not in _EMPTY:
                did = chat.docket_id or chat.path.stem
                return Decision(when, did, "chat", bullet.group(1))
    return None


def last_decision(records: list[Record]) -> Decision | None:
    """The newest of one project's verdicts and its newest chat's first decision."""
    found = [d for r in records if (d := _verdict(r))]
    if chat := _chat(records):
        found.append(chat)
    # same day: a real date beats a borrowed one, a verdict beats a chat
    return max(
        found, key=lambda d: (d.date, d.dated, d.kind == "verdict", d.id), default=None
    )


def decision_line(decision: Decision, width: int) -> str:
    text = " ".join(decision.text.split())
    if len(text) > width:
        text = text[: width - 1].rstrip() + "…"
    note = "" if decision.dated else " (idea date; no verdict_date)"
    return f"{decision.date.isoformat()} {decision.id} — {text}{note}"
