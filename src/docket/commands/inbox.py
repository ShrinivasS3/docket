"""docket inbox: what is waiting for one harness. Read-only; never reads stdin."""

from __future__ import annotations

import json

from docket import frontmatter as fm
from docket.config import Config
from docket.notes import Record, load_records, to_date


def _waiting(record: Record, to: str) -> bool:
    if record.status != "Open":
        return False
    if record.category == "Handoffs":
        return fm.get_field(record.fields, "to") == to
    # Claude is asked in the web chat; the user reads the local inbox.
    return record.category == "Questions" and fm.get_field(record.fields, "for") == {
        "web": "claude",
        "local": "me",
    }.get(to)


def age_key(record: Record) -> tuple[str, str]:
    created = to_date(record.fields.get("created"))
    return (created.isoformat() if created else "", record.docket_id or "")


def run_inbox(
    cfg: Config, *, to: str, project: str | None = None, as_json: bool = False
) -> str:
    records, _ = load_records(cfg.context)
    wanted = (project or "").strip().lower()
    found = sorted(
        (
            r
            for r in records
            if _waiting(r, to) and (not wanted or (r.project or "").lower() == wanted)
        ),
        # handoffs first, then questions; oldest first within each
        key=lambda r: (r.category != "Handoffs", *age_key(r)),
    )
    items = [
        {
            "id": r.docket_id,
            "kind": "handoff" if r.category == "Handoffs" else "question",
            "project": r.project,
            "title": r.title,
            "from": fm.get_field(r.fields, "from"),
            "created": age_key(r)[0],
            "path": r.path.relative_to(cfg.context).as_posix(),
        }
        for r in found
    ]
    if as_json:
        return json.dumps({"to": to, "items": items}, indent=2)
    if not items:
        return f"inbox {to}: empty"
    lines = [f"inbox {to}: {len(items)} open"]
    for item in items:
        source = f"from {item['from']}" if item["from"] else "question"
        lines.append(
            f"{item['id']}  {item['created']}  {item['project']}  {source}  "
            f"{item['title']}"
        )
        lines.append(f"  {item['path']}")
    return "\n".join(lines)
