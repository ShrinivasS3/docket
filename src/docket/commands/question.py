"""docket question: an open question for the user or for Claude, as
question-Q<NNNN>-<slug>.md: Open -> Done."""

from __future__ import annotations

from docket import frontmatter as fm
from docket import records as rec
from docket.config import Config
from docket.fsio import write_text
from docket.notes import load_records, next_number, slugify, today

CATEGORY = "Questions"
ID_PREFIX = "Q"
AUDIENCES = ("me", "claude")


def run_question_new(
    cfg: Config,
    *,
    project: str,
    audience: str,
    text: str,
    unattended: bool = False,
    dry_run: bool = False,
) -> str:
    text = rec.one_line(text, "--text")
    project = rec.anchor_name(cfg, project)
    records, _ = load_records(cfg.context)
    prefix = "[dry-run] " if dry_run else ""
    for record in records:
        if (
            record.category == CATEGORY
            and record.project == project
            and record.status == "Open"
            and fm.get_field(record.fields, "for") == audience
            and record.body.strip() == text
        ):
            return f"{prefix}unchanged  {record.path.name}: question already open"

    rec.ensure_anchors(cfg, [CATEGORY, project, "Open"], dry_run=dry_run)
    docket_id = (
        f"{ID_PREFIX}{next_number(records, ID_PREFIX, cfg.identity.id_block):04d}"
    )
    title = text if len(text) <= 80 else text[:79].rstrip() + "…"
    fields = {
        **rec.link_fields(CATEGORY, project),
        "status": fm.wikilink("Open"),
        "docket_id": docket_id,
        "title": title,
        "for": audience,
        "answer": "",
        "created": today(),
        **rec.provenance(),
        **cfg.identity.fields(unattended),
    }
    path = cfg.context / f"question-{docket_id}-{slugify(text, 50)}.md"
    write_text(cfg, path, fm.render(fields) + "\n" + text + "\n", dry_run=dry_run)
    return f"{prefix}created  {path.name}"


def run_question_done(cfg: Config, docket_id: str, *, answer: str) -> str:
    return rec.transition(
        cfg,
        docket_id,
        CATEGORY,
        before="Open",
        after="Done",
        updates={"answer": rec.one_line(answer, "--answer")},
    )
