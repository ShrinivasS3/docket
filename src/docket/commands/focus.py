"""docket focus: the week's primary and secondary project, in one record,
focus-F<NNNN>-weekly-focus.md, with a dated history line per change.

A role past its `--until` date reads as "choose next": nothing fills it but a
`set`. `show` and `hq` only read."""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass

from docket import frontmatter as fm
from docket import hq
from docket import records as rec
from docket.config import Config, DocketError
from docket.fsio import write_text
from docket.notes import Record, load_records, load_visible, next_number, to_date, today

CATEGORY = "Focus"
ID_PREFIX = "F"
ROLES = ("primary", "secondary")
HISTORY = "## History"
CHOOSE = "choose next"


@dataclass(frozen=True)
class Holding:
    project: str
    until: dt.date | None
    reason: str

    def expired(self, now: dt.date) -> bool:
        return self.until is not None and now > self.until

    def is_for(self, project: str) -> bool:
        return self.project.casefold() == project.casefold()


def _record(records: list[Record]) -> Record | None:
    found = [r for r in records if r.category == CATEGORY]
    if len(found) > 1:
        names = ", ".join(sorted(r.path.name for r in found))
        raise DocketError(f"more than one focus record; merge them by hand: {names}")
    return found[0] if found else None


def _holdings(record: Record | None) -> dict[str, Holding | None]:
    held: dict[str, Holding | None] = dict.fromkeys(ROLES)
    for role in ROLES if record else ():
        if project := fm.get_field(record.fields, role):
            raw = record.fields.get(f"{role}_until")
            until = to_date(raw)
            if raw and until is None:
                raise DocketError(f"{record.path.name}: {role}_until is not a date")
            reason = fm.get_field(record.fields, f"{role}_reason") or ""
            held[role] = Holding(project, until, reason)
    return held


def current(cfg: Config, now: dt.date) -> dict:
    """Each role as of `now`, and the history. A role nobody holds, or whose
    date has passed, has no project."""
    record = _record(load_visible(cfg.context))
    view: dict = {}
    for role, holding in _holdings(record).items():
        live = holding if holding and not holding.expired(now) else None
        view[role] = {
            "project": live.project if live else None,
            "until": live.until.isoformat() if live and live.until else None,
            "reason": live.reason if live else None,
            "ran_out": (
                {"project": holding.project, "until": holding.until.isoformat()}
                if holding and not live
                else None
            ),
        }
    lines = record.body.split("\n") if record else []
    view["history"] = [line[2:] for line in lines if line.startswith("- ")]
    return view


def _project(cfg: Config, name: str) -> str:
    """The project's anchor, or an area's name when it has none. A typo would
    otherwise take a role and push a real project out."""
    wanted = rec.one_line(name, "<project>").casefold()
    source = cfg.hq.areas or cfg.personal / "areas.yaml"
    areas = hq.load_areas(source) if source.is_file() else []
    for area in areas:
        if wanted in (area.name.casefold(), area.anchor.casefold()):
            return area.anchor or area.name
    for anchor in hq.project_anchors(cfg):
        if anchor.casefold() == wanted:
            return anchor
    raise DocketError(f"{name!r} is neither a project anchor nor an area")


def _move(
    held: dict[str, Holding | None], role: str, new: Holding, now: dt.date
) -> tuple[dict[str, Holding | None], list[str]]:
    """The roles after `new` takes `role`, and what happened to the others."""
    after = dict(held)
    notes = []
    old = held[role]
    if old and old.is_for(new.project):
        old = None
    if role == "primary":
        second = held["secondary"]
        if second and second.is_for(new.project):
            after["secondary"] = second = None
        if old and old.expired(now):
            # it holds nothing, so it does not push a live secondary out
            notes.append(f"{old.project} parked, its date had passed")
        elif old:
            if second:
                notes.append(f"{second.project} parked")
            after["secondary"] = old
            notes.append(f"{old.project} moved to secondary")
    else:
        if old:
            notes.append(f"{old.project} parked")
        if held["primary"] and held["primary"].is_for(new.project):
            after["primary"] = None
            notes.append("primary left empty")
    after[role] = new
    return after, notes


def run_focus_set(
    cfg: Config,
    project: str,
    *,
    role: str,
    reason: str,
    until: str | None = None,
    unattended: bool = False,
    dry_run: bool = False,
) -> str:
    reason = rec.one_line(reason, "--reason")
    now = today()
    last = None
    if until is not None:
        last = to_date(until)
        if last is None or last < now:
            raise DocketError("--until must be YYYY-MM-DD, today or later")
    project = _project(cfg, project)
    new = Holding(project, last, reason)
    prefix = "[dry-run] " if dry_run else ""
    with rec.locked(cfg.context):
        records, _ = load_records(cfg.context)
        record = _record(records)
        held = _holdings(record)
        if held[role] == new:
            return f"{prefix}unchanged  {project} is already {role}"
        after, notes = _move(held, role, new, now)

        entry = f"- {now.isoformat()} · {project} set as {role}"
        entry += f" until {last.isoformat()}" if last else ""
        entry += f" · reason: {reason}"
        entry += "".join(f" · {note}" for note in notes)
        if cfg.identity.present and not cfg.identity.resolve(unattended):
            entry += " · unattended"

        values: dict = {}
        for name, holding in after.items():
            values[name] = holding.project if holding else ""
            values[f"{name}_until"] = (holding and holding.until) or ""
            values[f"{name}_reason"] = holding.reason if holding else ""

        if record is None:
            rec.ensure_anchors(cfg, [CATEGORY], dry_run=dry_run)
            number = next_number(records, ID_PREFIX, cfg.identity.id_block)
            docket_id = f"{ID_PREFIX}{number:04d}"
            fields = {
                "categories": fm.wikilink(CATEGORY),
                "docket_id": docket_id,
                "title": "Weekly focus",
                **values,
                "created": now,
                **rec.provenance(),
                **cfg.identity.fields(unattended),
            }
            path = cfg.context / f"focus-{docket_id}-weekly-focus.md"
            text = f"{fm.render(fields)}\n{HISTORY}\n\n{entry}\n"
        else:
            path = record.path
            fm_text = record.fm_text
            for key, value in values.items():
                fm_text = fm.set_field(fm_text, key, value)
            record.body = f"{record.body.rstrip()}\n{entry}\n"
            text = record.with_frontmatter(fm_text)
        write_text(cfg, path, text, dry_run=dry_run)
    head = f"{prefix}{role}  {project}"
    return "\n".join([head, *(f"  {note}" for note in notes)])


def run_focus_show(cfg: Config, *, as_json: bool = False) -> str:
    now = today()
    view = current(cfg, now)
    if as_json:
        return json.dumps(
            {"generated": now.isoformat(), **view}, indent=2, ensure_ascii=False
        )
    lines = [f"focus, {now.isoformat()}"]
    for role in ROLES:
        held = view[role]
        if held["project"]:
            until = f" (until {held['until']})" if held["until"] else ""
            text = f"{held['project']}{until} — {held['reason']}"
        else:
            ran = held["ran_out"]
            text = CHOOSE
            if ran:
                text += f" ({ran['project']} ran out {ran['until']})"
        lines.append(f"{role + ':':<11}{text}")
    return "\n".join(lines)
