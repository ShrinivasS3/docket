"""docket handoff: work passed between harnesses as handoff-H<NNNN>-<slug>.md,
claimed before it is acted on: Open -> Taken -> Done."""

from __future__ import annotations

from docket import frontmatter as fm
from docket import records as rec
from docket.config import Config, DocketError
from docket.fsio import write_text
from docket.notes import Record, load_records, next_number, slugify, today

CATEGORY = "Handoffs"
ID_PREFIX = "H"
HARNESSES = ("local", "web", "cc", "hermes")


def _origin(cfg: Config, records: list[Record], ref: str) -> str:
    """A ref naming a record (by id or file name) is pinned to that file's blob;
    anything else is stored as given."""
    wanted = ref.lower()
    for record in records:
        name = record.path.name.lower()
        if wanted in ((record.docket_id or "").lower(), name, name[: -len(".md")]):
            return rec.origin_of(cfg, record.path, record.text)
    return ref


def run_handoff_new(
    cfg: Config,
    *,
    to: str,
    sender: str,
    project: str,
    title: str,
    file: str,
    harness: str,
    model: str,
    origin: str | None = None,
    unattended: bool = False,
    dry_run: bool = False,
) -> str:
    title = rec.one_line(title, "--title")
    harness = rec.one_line(harness, "--harness")
    model = rec.one_line(model, "--model")
    project = rec.anchor_name(cfg, project)
    body = rec.read_input(file).strip("\n")
    if not body.strip():
        raise DocketError("--file is empty: a handoff needs a body")
    records, _ = load_records(cfg.context)
    prefix = "[dry-run] " if dry_run else ""
    for record in records:
        if (
            record.category == CATEGORY
            and record.project == project
            and record.status != "Done"
            and fm.get_field(record.fields, "title") == title
            and fm.get_field(record.fields, "from") == sender
            and fm.get_field(record.fields, "to") == to
            and record.body.strip("\n") == body
        ):
            return f"{prefix}unchanged  {record.path.name}: handoff already filed"

    rec.ensure_anchors(cfg, [CATEGORY, project, "Open"], dry_run=dry_run)
    docket_id = (
        f"{ID_PREFIX}{next_number(records, ID_PREFIX, cfg.identity.id_block):04d}"
    )
    fields = {
        **rec.link_fields(CATEGORY, project),
        "status": fm.wikilink("Open"),
        "docket_id": docket_id,
        "title": title,
        "from": sender,
        "to": to,
        "taken_by": "",
        "result": "",
        "created": today(),
        **rec.provenance(
            harness,
            model,
            _origin(cfg, records, rec.one_line(origin, "", required=False)),
        ),
        **cfg.identity.fields(unattended),
    }
    path = cfg.context / f"handoff-{docket_id}-{slugify(title, 50)}.md"
    write_text(cfg, path, fm.render(fields) + "\n" + body + "\n", dry_run=dry_run)
    return f"{prefix}created  {path.name}"


def run_handoff_take(cfg: Config, docket_id: str, *, by: str) -> str:
    by = rec.one_line(by, "--by")
    harness, _, model = by.partition("/")
    if not harness or not model:
        raise DocketError("--by takes <harness>/<model>")
    return rec.transition(
        cfg,
        docket_id,
        CATEGORY,
        before="Open",
        after="Taken",
        updates={"taken_by": by},
    )


def run_handoff_done(cfg: Config, docket_id: str, *, result: str) -> str:
    return rec.transition(
        cfg,
        docket_id,
        CATEGORY,
        before="Taken",
        after="Done",
        updates={"result": rec.one_line(result, "--result")},
    )
