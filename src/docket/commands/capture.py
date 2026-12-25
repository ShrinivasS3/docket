"""docket capture: file a thought as capture-K<NNNN>-<slug>.md, and append a dated
bullet to the scratch block of Dashboard.md where there is one."""

from __future__ import annotations

import re
import sys

from docket import frontmatter as fm
from docket import records as rec
from docket.config import Config, DocketError
from docket.fsio import read_text, write_text
from docket.markers import Doc
from docket.notes import load_records, next_number, slugify, today

BLOCK = "scratch"
CATEGORY = "Captures"
ID_PREFIX = "K"
# `- 2026-09-03: text` with an optional age annotation ` · 3d` added by dash.
BULLET = re.compile(r"^- (\d{4}-\d{2}-\d{2}): (.*?)(?: · (\d+)d)?$")


def format_bullet(date_text: str, text: str, age: int | None = None) -> str:
    line = f"- {date_text}: {text}"
    return f"{line} · {age}d" if age is not None else line


def _record(
    cfg: Config, text: str, project: str | None, unattended: bool, dry_run: bool
) -> str:
    project = rec.anchor_name(cfg, project) if project is not None else None
    records, _ = load_records(cfg.context)
    prefix = "[dry-run] " if dry_run else ""
    for record in records:
        if (
            record.category == CATEGORY
            and record.project == project
            and record.status == "Open"
            and record.body.strip() == text
        ):
            return f"{prefix}unchanged  {record.path.name}: already captured"

    anchors = [CATEGORY, "Open", *([project] if project else [])]
    rec.ensure_anchors(cfg, anchors, dry_run=dry_run)
    docket_id = (
        f"{ID_PREFIX}{next_number(records, ID_PREFIX, cfg.identity.id_block):04d}"
    )
    links = {"categories": fm.wikilink(CATEGORY)}
    if project:
        links["type"] = fm.wikilink(project)
    fields = {
        **links,
        "status": fm.wikilink("Open"),
        "docket_id": docket_id,
        "title": text if len(text) <= 80 else text[:79].rstrip() + "…",
        "created": today(),
        **rec.provenance(),
        **cfg.identity.fields(unattended),
    }
    path = cfg.context / f"capture-{docket_id}-{slugify(text, 50)}.md"
    write_text(cfg, path, fm.render(fields) + "\n" + text + "\n", dry_run=dry_run)
    return f"{prefix}created  {path.name}"


def _bullet(cfg: Config, text: str, dry_run: bool) -> str:
    path = cfg.dashboard
    doc = Doc.from_text(read_text(path))
    created = doc.ensure_block_after_rule(BLOCK)
    stamp = today().isoformat()
    prefix = "[dry-run] " if dry_run else ""
    for line in doc.block_lines(BLOCK) or []:
        match = BULLET.match(line)
        if match and (match.group(1), match.group(2)) == (stamp, text):
            return f"{prefix}unchanged  {path.name}: already captured today"
    doc.append_to_block(BLOCK, [format_bullet(stamp, text)])
    write_text(cfg, path, doc.to_text(), dry_run=dry_run)
    note = " (created scratch markers)" if created else ""
    return f"{prefix}captured  {path.name}: {format_bullet(stamp, text)}{note}"


def run_capture(
    cfg: Config,
    text: str,
    *,
    project: str | None = None,
    unattended: bool = False,
    dry_run: bool = False,
) -> str:
    text = " ".join(text.split())
    if not text:
        raise DocketError("capture text is empty")
    has_dashboard = cfg.dashboard.is_file()
    if has_dashboard:
        cfg.assert_inside_roots(cfg.dashboard)  # refuse before any write
    lines = [_record(cfg, text, project, unattended, dry_run)]
    if has_dashboard:
        lines.append(_bullet(cfg, text, dry_run))
    else:
        print(
            f"warning: dashboard not found: {cfg.dashboard}; no scratch bullet",
            file=sys.stderr,
        )
    return "\n".join(lines)
