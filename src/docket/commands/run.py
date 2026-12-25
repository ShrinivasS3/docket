"""docket run record: one metric row in the repo's results ledger. Evidence only,
never a verdict."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path

from docket import gitinfo
from docket import records as rec
from docket.commands.brief import LEDGERS, current_repo, resolve_project
from docket.config import Config, DocketError
from docket.fsio import read_text, write_text
from docket.notes import load_records, today

COLUMNS = (
    "date",
    "run_id",
    "idea_id",
    "metric",
    "value",
    "note",
    "commit",
    "device",
    "attended",
)
# column names existing ledgers use for the same thing
ALIASES = {"run": "run_id", "idea": "idea_id", "notes": "note"}
REQUIRED = ("run_id", "idea_id", "metric", "value")


def _commit(repo) -> str:
    if not gitinfo.has_git(repo):
        return ""
    try:
        return gitinfo.run_git(repo, "rev-parse", "--short", "HEAD").strip()
    except DocketError:  # no commits yet
        return ""


def _append(cfg: Config, path: Path, row: dict, dry_run: bool) -> list[str]:
    """Add `row` to the ledger under its own header; returns the column names."""
    text = read_text(path) if path.is_file() else "\t".join(COLUMNS) + "\n"
    lines = [
        line
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not lines:
        lines = ["\t".join(COLUMNS)]
        text += ("" if not text or text.endswith("\n") else "\n") + lines[0] + "\n"
    header = [h.strip().lower() for h in lines[0].split("\t")]
    names = [ALIASES.get(h, h) for h in header]
    missing = [c for c in REQUIRED if c not in names]
    if missing:
        raise DocketError(f"{path} has no column for: {', '.join(missing)}")
    newline = "\r\n" if "\r\n" in text else "\n"
    if not text.endswith("\n"):
        text += newline
    cells = "\t".join(row.get(n, "") for n in names)
    write_text(cfg, path, text + cells + newline, dry_run=dry_run)
    return names


def run_run_record(
    cfg: Config,
    *,
    run_id: str,
    idea: str,
    metric: str,
    value: str,
    note: str | None = None,
    project: str | None = None,
    unattended: bool = False,
    dry_run: bool = False,
) -> tuple[str, str]:
    """(report, warning); the warning is "" when every field was recorded."""
    run_id = rec.one_line(run_id, "--run-id")
    if run_id.startswith("#"):
        raise DocketError("--run-id cannot start with #: that marks a comment row")
    metric = rec.one_line(metric, "--metric")
    value = rec.one_line(value, "--value")
    note = rec.one_line(note, "--note", required=False)
    name = project or current_repo(cfg)
    if not name:
        raise DocketError("not inside a project repo: pass --project <name>")
    repo, _ = resolve_project(cfg, name)
    records, _ = load_records(cfg.context)
    idea_id = rec.find_record(records, idea, "Ideas").docket_id

    identity = cfg.identity.fields(unattended)
    attended = identity.get("attended", False if unattended else None)
    row = {
        "date": today().isoformat(),
        "run_id": run_id,
        "idea_id": idea_id,
        "metric": metric,
        "value": value,
        "note": note,
        "commit": _commit(repo),
        "device": identity.get("device", ""),
        "attended": "" if attended is None else str(attended).lower(),
    }

    # the repo lock covers creating the ledger; the file lock covers a ledger
    # that two repos reach through a symlink
    with rec.locked(repo):
        path = next((repo / r for r in LEDGERS if (repo / r).is_file()), None)
        path = (path or repo / LEDGERS[0]).resolve()  # write through a symlink
        with rec.locked(path) if path.is_file() else nullcontext():
            names = _append(cfg, path, row, dry_run)

    prefix = "[dry-run] " if dry_run else ""
    report = f"{prefix}recorded  {path}: {run_id} {idea_id} {metric}={value}"
    dropped = [c for c in COLUMNS if row[c] and c not in names]
    warning = (
        f"warning: {path.name} has no column for {', '.join(dropped)}; not recorded"
        if dropped
        else ""
    )
    return report, warning
