"""docket state: everything needed to answer "where is project P", from files and
git, in one call. No model call, no network, no writes, no stdin.

`gather` collects the fields and `render` fits them to BUDGET_CHARS by clipping
text, never by dropping ideas. `--json` prints what `gather` returned, unclipped.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import asdict
from pathlib import Path

from docket import frontmatter as fm
from docket import gitinfo
from docket.commands.brief import (
    _clip,
    _gotcha_hits,
    _waiting,
    branch_line,
    pick_idea,
    project_deadlines,
    resolve_project,
    standing_claim,
)
from docket.commands.idea import _summary_of
from docket.commands.paper import newest_first
from docket.config import Config
from docket.decision import Decision, decision_line, last_decision
from docket.hq import commits
from docket.notes import Record, load_visible, to_date, today

BUDGET_CHARS = 3000
IDEAS = 8
COMMITS = 5
GOTCHAS = 3
PAPERS = 3
DEADLINES = 3
_NO_CLIP = 10**9

# (claim, title, gate, summary, waiting items): tried in order until the text fits
_FITS = (
    (220, 60, 1200, 600, 4),
    (160, 48, 1200, 300, 3),
    (120, 40, 900, 160, 2),
    (80, 30, 600, 80, 1),
    (60, 20, 400, 60, 1),
)


def _iso(value: object) -> str | None:
    when = to_date(value)
    return None if when is None else when.isoformat()


def _verdict(record: Record) -> str:
    return fm.get_field(record.fields, "verdict") or "pending"


def _idea(record: Record) -> dict:
    return {
        "id": record.docket_id or record.path.stem,
        "status": record.status,
        "verdict": _verdict(record),
        "date": _iso(record.fields.get("created")),
        "title": record.title,
    }


def _active(record: Record) -> dict:
    return {
        **_idea(record),
        "gate": fm.get_field(record.fields, "gate") or "",
        "gate_date": _iso(record.fields.get("gate_date")),
        "summary": _summary_of(record.body),
    }


def _commits(repo: Path, ignore: tuple[str, ...]) -> list[dict]:
    if not gitinfo.has_git(repo):
        return []
    found = sorted(commits(repo, ignore=ignore), key=lambda c: (-c.stamp, c.sha))[
        :COMMITS
    ]
    return [
        {"date": c.date.isoformat(), "sha": c.sha[:7], "subject": c.subject}
        for c in found
    ]


def gather(cfg: Config, name: str) -> dict:
    repo, pid = resolve_project(cfg, name)
    now = today()
    records = load_visible(cfg.context)
    mine = [r for r in records if (r.project or "").lower() == pid.lower()]
    branch = gitinfo.current_branch(repo) if gitinfo.has_git(repo) else None
    ideas = sorted(
        (r for r in mine if r.category == "Ideas"),
        key=lambda r: (to_date(r.fields.get("created")) or dt.date.min,
                       r.docket_id or ""),
        reverse=True,
    )  # fmt: skip
    active = pick_idea(mine, branch)
    by_id = {r.docket_id: r for r in records if r.category == "Gotchas"}
    hits = [by_id[did] for _, did, _ in _gotcha_hits(records, mine, pid)]
    newest = sorted(
        hits,
        key=lambda r: (to_date(r.fields.get("created")) or dt.date.min,
                       r.docket_id or ""),
        reverse=True,
    )  # fmt: skip
    unread = newest_first(
        [r for r in mine if r.category == "Papers" and r.status == "Unread"]
    )
    decision = last_decision(mine)
    if decision:
        decision = {**asdict(decision), "date": decision.date.isoformat()}
    return {
        "project": pid,
        "date": now.isoformat(),
        "claim": standing_claim(repo, _NO_CLIP),
        "branch": branch_line(repo),
        "active_idea": None if active is None else _active(active),
        "ideas_total": len(ideas),
        "ideas": [_idea(r) for r in ideas[:IDEAS]],
        "last_decision": decision,
        "handoffs": [
            {"id": r.docket_id, "to": fm.get_field(r.fields, "to"), "title": r.title}
            for r in _waiting(mine, "Handoffs")
        ],
        "questions": [
            {"id": r.docket_id, "for": fm.get_field(r.fields, "for"), "title": r.title}
            for r in _waiting(mine, "Questions")
        ],
        "papers_total": len(unread),
        "papers": [
            {
                "id": r.docket_id,
                "title": r.title,
                "url": fm.get_field(r.fields, "url"),
            }
            for r in unread[:PAPERS]
        ],
        "commits": _commits(repo, cfg.hq.ignore_paths),
        "gotchas": [{"id": r.docket_id, "title": r.title} for r in newest[:GOTCHAS]],
        "deadlines": [
            {"venue": venue, "date": when.isoformat(), "days": days}
            for days, venue, when in project_deadlines(
                cfg, {pid.lower(), repo.name.lower()}, now
            )[:DEADLINES]
        ],
    }


def _block(label: str, items: list[str], more: int = 0) -> list[str]:
    if not items:
        return [f"{label}: none"]
    head = f"{label}:" + (f" (+{more} more)" if more > 0 else "")
    return [head, *(f"  {item}" for item in items)]


def render(data: dict, fit: tuple[int, int, int, int, int]) -> str:
    claim_w, title_w, gate_w, summary_w, limit = fit
    lines = [f"# {data['project']} — state, {data['date']}"]
    claim = _clip(data["claim"], claim_w) if data["claim"] else "none"
    lines += [f"Standing claim: {claim}", f"Branch: {data['branch']}"]

    active = data["active_idea"]
    if active is None:
        lines.append("Active idea: none")
    else:
        lines += [
            f"Active idea: {active['id']} — {_clip(active['title'], title_w)}",
            f"  status {active['status']} · verdict {active['verdict']} · "
            f"gate date {active['gate_date'] or 'none'}",
            f"  Gate: {_clip(active['gate'], gate_w) or 'none set'}",
            f"  Summary: {_clip(active['summary'], summary_w) or 'none'}",
        ]

    lines += _block(
        "Ideas, newest first",
        [
            f"{i['id']} · {i['status']} · {i['verdict']} · {i['date']} · "
            f"{_clip(i['title'], title_w)}"
            for i in data["ideas"]
        ],
        data["ideas_total"] - len(data["ideas"]),
    )

    decision = data["last_decision"]
    if decision is None:
        lines.append("Last decision: none")
    else:
        made = dt.date.fromisoformat(decision["date"])
        shown = Decision(**{**decision, "date": made})
        lines.append(f"Last decision: {decision_line(shown, claim_w)}")

    for label, key, field, verb in (
        ("Open handoffs", "handoffs", "to", "to"),
        ("Open questions", "questions", "for", "for"),
    ):
        lines += _block(
            label,
            [
                f"{r['id']} {verb} {r[field]} · {_clip(r['title'], title_w)}"
                for r in data[key][:limit]
            ],
            len(data[key]) - limit,
        )
    lines += _block(
        "Unread papers",
        [f"{p['id']} {_clip(p['title'], title_w + 12)}" for p in data["papers"]],
        data["papers_total"] - len(data["papers"]),
    )
    lines += _block(
        "Newest commits",
        [f"{c['date']} {_clip(c['subject'], title_w + 12)}" for c in data["commits"]],
    )
    lines += _block(
        "Newest gotchas",
        [f"{g['id']} {_clip(g['title'], title_w + 12)}" for g in data["gotchas"]],
    )
    lines += _block(
        "Deadlines",
        [f"{d['date']} ({d['days']:+d}d) {d['venue']}" for d in data["deadlines"]],
    )
    return "\n".join(lines)


def run_state(cfg: Config, name: str, *, as_json: bool = False) -> str:
    data = gather(cfg, name)
    if as_json:
        return json.dumps(data, indent=2, ensure_ascii=False)
    text = ""
    for fit in _FITS:
        text = render(data, fit)
        if len(text) <= BUDGET_CHARS:
            return text
    return text[: BUDGET_CHARS - 1].rstrip() + "…"
