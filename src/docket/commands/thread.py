"""docket thread new: write thread-T<NNNN>-<slug>.md, a working thread whose body
people and models then edit freely."""

from __future__ import annotations

from docket import frontmatter as fm
from docket import records as rec
from docket.config import Config
from docket.fsio import write_text
from docket.notes import load_records, next_number, slugify, today

CATEGORY = "Threads"
ID_PREFIX = "T"
STATUS = "Open"
CLOSED = "Done"
BODY = "\n## Summary\n\n## Q1 — me\n"


def run_thread_new(
    cfg: Config,
    *,
    project: str,
    title: str,
    scope: str = "all",
    unattended: bool = False,
    dry_run: bool = False,
) -> str:
    title = rec.one_line(title, "--title")
    project = rec.anchor_name(cfg, project)
    records, _ = load_records(cfg.context)
    for record in records:
        if (
            record.category == CATEGORY
            and record.project == project
            and fm.get_field(record.fields, "title") == title
        ):
            return f"unchanged  {record.path.name}: thread already exists"

    rec.ensure_anchors(cfg, [CATEGORY, project, STATUS], dry_run=dry_run)
    docket_id = (
        f"{ID_PREFIX}{next_number(records, ID_PREFIX, cfg.identity.id_block):04d}"
    )
    fields = {
        **rec.link_fields(CATEGORY, project),
        "status": fm.wikilink(STATUS),
        "docket_id": docket_id,
        "title": title,
        "scope": scope,
        "harnesses": [],
        "chats": [],
        "created": today(),
        **rec.provenance(),
        **cfg.identity.fields(unattended),
    }
    path = cfg.context / f"thread-{docket_id}-{slugify(title, 50)}.md"
    write_text(cfg, path, fm.render(fields) + BODY, dry_run=dry_run)
    prefix = "[dry-run] " if dry_run else ""
    return f"{prefix}created  {path.name}"


def run_thread_close(cfg: Config, docket_id: str) -> str:
    return rec.transition(
        cfg, docket_id, CATEGORY, before=STATUS, after=CLOSED, updates={}
    )
