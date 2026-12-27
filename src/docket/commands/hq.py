"""docket hq: write HQ.html, one generated read-only page of every area.

It reads git, both vaults, areas.yaml and schedule.yaml. It writes only the page
(or the areas draft), and refuses a target inside either vault. It never reads
stdin."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import yaml

from docket import hq, hqpage, hqsum, hqweek, timeline, todo
from docket.commands import focus
from docket.config import Config, DocketError, Refused
from docket.notes import today

AREAS_FILE = "areas.yaml"
SCHEDULE_FILE = "schedule.yaml"
DRAFT_HEADER = """\
# Draft written by `docket hq --draft-areas`. Edit it, then save it as
# areas.yaml where [hq] areas points (default: the personal vault).
# kind: research | course | work | hobby      hub: lab | personal
# Optional: repo (name or list), anchor, notes (globs or "#tags", quoted),
# folders, habit.
"""


def _hub_dir(cfg: Config) -> Path:
    return cfg.projects.expanduser().parent / "hub"


def _outside_vaults(cfg: Config, target: Path) -> Path:
    resolved = target.expanduser().resolve()
    for root in (cfg.context, cfg.personal):
        if resolved.is_relative_to(root.expanduser().resolve()):
            raise DocketError(f"hq never writes inside a vault: {target}")
    return target.expanduser()


def _draft(cfg: Config, dry_run: bool) -> str:
    path = _outside_vaults(cfg, _hub_dir(cfg) / "areas.draft.yaml")
    entries = hq.draft_areas(cfg)
    text = DRAFT_HEADER + yaml.safe_dump(
        {"areas": entries}, sort_keys=False, allow_unicode=True
    )
    if path.is_file() and path.read_text(encoding="utf-8") != text:
        raise Refused(f"{path} exists and differs; move it first. Nothing written.")
    if dry_run:
        return f"[dry-run] would write {path} ({len(entries)} areas)"
    changed = hqpage.write_page(path, text)
    verb = "wrote" if changed else "unchanged"
    return f"{verb}  {path} ({len(entries)} areas)"


def _table(areas: list[dict]) -> list[str]:
    width = max(len(a["name"]) for a in areas)
    return [
        f"{a['name']:<{width}}  {a['status']:<7}  {a['last_event'] or '-':<10}  "
        f"{a['events']} events, {a['events_14d']} in 14d"
        for a in areas
    ]


def run_hq(
    cfg: Config,
    *,
    areas: str | None = None,
    as_json: bool = False,
    draft: bool = False,
    summaries: bool = False,
    dry_run: bool = False,
) -> str:
    if draft:
        return _draft(cfg, dry_run)
    source = Path(areas).expanduser() if areas else cfg.hq.areas
    source = source or cfg.personal / AREAS_FILE
    if not source.is_file():
        raise DocketError(
            f"no areas file at {source}; run `docket hq --draft-areas` and edit it"
        )
    schedule = cfg.hq.schedule or cfg.personal / SCHEDULE_FILE
    data = hq.read_yaml(schedule) if schedule.is_file() else None
    plan = hqweek.parse_schedule(data, str(schedule))
    now = today()
    listed = hq.load_areas(source)
    sources = hq.Sources(cfg, now)
    built = hq.build(sources, listed)
    dated = hqweek.build_dated(sources, listed, plan, now)
    report_line = hqsum.summarize(
        cfg, listed, built, sources, generate=summaries and not dry_run
    )
    held = focus.current(cfg, now)
    focused = hq.focus_view(sources, listed, built, held)
    dates = timeline.build(cfg, sources.records, held, now)
    todos = todo.load(cfg, [a.name for a in listed], now)
    if as_json:
        report = {
            "generated": now.isoformat(),
            "focus": focused,
            **dated,
            "areas": built,
            "timeline": dates,
            "todos": [t.as_json() for t in todos],
        }
        return json.dumps(report, indent=2)
    target = _outside_vaults(cfg, cfg.hq.output or _hub_dir(cfg) / "HQ.html")
    if dry_run:
        head = f"[dry-run] would write {target}"
    else:
        page = hqpage.render(
            built,
            dated,
            focused,
            dates,
            hq.project_cards(sources, listed, built),
            hq.hermes_card(sources),
            now,
            [t.as_json() for t in todos],
            dt.datetime.now().hour,
        )
        changed = hqpage.write_page(target, page)
        head = f"{'wrote' if changed else 'unchanged'}  {target}"
    return "\n".join([head, *_table(built), *filter(None, [report_line])])
