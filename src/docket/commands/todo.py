"""docket todo: list the open to-dos, or `add` one line to the to-do file."""

from __future__ import annotations

import json
from pathlib import Path

from docket import hq, todo
from docket.commands.hq import AREAS_FILE
from docket.config import Config
from docket.notes import today


def _area_names(cfg: Config) -> list[str]:
    source: Path = cfg.hq.areas or cfg.personal / AREAS_FILE
    return [a.name for a in hq.load_areas(source)] if source.is_file() else []


def _describe(item: todo.Todo) -> str:
    when = "-"
    if item.due:
        when = f"{item.due}{' overdue' if item.overdue else ''}"
    effort = f"{item.effort_min}m" if item.effort_min is not None else "-"
    return (
        f"{when:<18}  {effort:>5}  {item.area}: {item.text}  ({item.note}:{item.line})"
    )


def run_todo_list(
    cfg: Config,
    *,
    area: str | None = None,
    max_minutes: int | None = None,
    due_only: bool = False,
    as_json: bool = False,
) -> str:
    items = todo.load(cfg, _area_names(cfg), today())
    if area:
        items = [i for i in items if i.area.casefold() == area.casefold()]
    if max_minutes is not None:  # an unknown effort may not fit
        items = [
            i for i in items if i.effort_min is not None and i.effort_min <= max_minutes
        ]
    if due_only:
        items = [i for i in items if i.due]
    if as_json:
        return json.dumps([i.as_json() for i in items], indent=2)
    return "\n".join(map(_describe, items)) if items else "no open to-dos"


def run_todo_add(
    cfg: Config,
    text: str,
    *,
    due: str | None,
    open_ended: bool,
    tags: list[str],
    effort: str | None,
    dry_run: bool,
) -> str:
    line = todo.format_line(
        text, due=due, open_ended=open_ended, tags=tags, effort=effort
    )
    todo.append(cfg, line, dry_run=dry_run)
    return f"[dry-run] {line}" if dry_run else line
