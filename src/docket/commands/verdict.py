"""docket idea verdict: the user's judgement on an idea, written into its record.

Only a person sets a verdict, so an unattended run is refused.
"""

from __future__ import annotations

from docket import frontmatter as fm
from docket import records as rec
from docket.config import Config, DocketError, Refused
from docket.fsio import write_text
from docket.notes import (
    HAND_STATUSES,
    MANAGED_STATUSES,
    VERDICT_ALIASES,
    VERDICTS,
    load_records,
    today,
)

STATUSES = sorted(MANAGED_STATUSES | HAND_STATUSES)
NOTE_HEAD = "**Verdict note.**"


def _choose(value: str, choices: tuple[str, ...] | list[str], flag: str) -> str:
    found = {c.lower(): c for c in choices}.get(value.strip().lower())
    if found is None:
        raise DocketError(f"{flag} must be one of: {', '.join(choices)}")
    return found


def run_idea_verdict(
    cfg: Config,
    docket_id: str,
    *,
    verdict: str,
    status: str | None = None,
    note: str | None = None,
    unattended: bool = False,
    dry_run: bool = False,
) -> str:
    if not cfg.identity.resolve(unattended):
        raise Refused("only a person sets a verdict; nothing written")
    alias = VERDICT_ALIASES.get(verdict.strip().lower(), verdict)
    verdict = _choose(alias, VERDICTS, "--verdict")
    if status is not None:
        status = _choose(status, STATUSES, "--status")
    note = rec.one_line(note, "--note") if note is not None else ""

    records, _ = load_records(cfg.context)
    record = rec.find_record(records, docket_id, "Ideas")
    now = today()
    fm_text = fm.set_field(record.fm_text, "verdict", verdict)
    fm_text = fm.set_field(fm_text, "verdict_date", now)
    if status is not None:
        rec.ensure_anchors(cfg, [status], dry_run=dry_run)
        fm_text = fm.set_field(fm_text, "status", fm.wikilink(status))
    if note:
        # Appended, never replaced: an earlier judgement's reason stays readable.
        line = f"{NOTE_HEAD} ({now.isoformat()}, {verdict}) {note}"
        if line not in record.body:
            record.body = record.body.rstrip("\n") + f"\n\n{line}\n"
    write_text(cfg, record.path, record.with_frontmatter(fm_text), dry_run=dry_run)
    prefix = "[dry-run] " if dry_run else ""
    return f"{prefix}verdict    {record.path.name}: {verdict}"
