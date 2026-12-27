"""HQ.html: one self-contained page, a bento grid of cards around a Gantt
timeline. It is HTML, CSS and inline SVG with no script. Nothing in it loads from
the network: the policy meta tag forbids every fetch, and web URLs found in
commit subjects or notes are replaced by "[link]"."""

from __future__ import annotations

import datetime as dt
import html
import re
from pathlib import Path
from urllib.parse import quote

_URL = re.compile(r"(?i)\bhttps?://\S+")

BACK_DAYS = 7  # the timeline runs from one week back
AHEAD_DAYS = 56  # to eight weeks ahead
SHOWN = 5  # list items before the rest folds away
QUICK_MIN = 30  # an effort this short is listed first
SPARE_SHOWN = 12  # undated to-dos shown before the rest folds away

CSS = """
:root{--cream:#F2EFE4;--ink:#2E251E;--accent:#FF8521;--line:#2e251e26}
*{box-sizing:border-box}
body{margin:0 auto;max-width:1400px;padding:20px;background:var(--cream);
color:var(--ink);font:14px/1.45 Inter,system-ui,-apple-system,sans-serif}
h1,h2,h3{font-family:'Playfair Display',Georgia,serif;margin:0}
h1{font-size:26px}
h2{font-size:18px;margin-bottom:8px}
h3{font-size:14px;margin:10px 0 2px}
a{color:inherit;text-decoration-color:var(--accent)}
ul{margin:0;padding-left:18px}
p{margin:6px 0 0}
summary{cursor:pointer}
.muted{opacity:.65}
.late,.due{color:var(--accent);font-weight:600}
.bento{display:grid;gap:14px;grid-template-columns:repeat(12,minmax(0,1fr));
margin-top:12px}
.card{grid-column:span 4;border:1px solid var(--line);border-radius:14px;
padding:14px 16px;min-width:0;overflow-wrap:anywhere}
.focus{grid-column:span 8;border-top:4px solid var(--accent)}
.wide{grid-column:1/-1}
.primary{font-size:28px;font-family:'Playfair Display',Georgia,serif}
.role{font-size:11px;text-transform:uppercase;letter-spacing:.08em;opacity:.65}
.second{border-top:1px solid var(--line);margin-top:10px;padding-top:8px}
.tag{font-size:11px;border:1px solid var(--line);border-radius:99px;padding:0 7px;
margin-left:6px;font-family:Inter,system-ui,sans-serif}
.hot .tag.status{background:var(--accent);border-color:var(--accent)}
.warm .tag.status{border-color:var(--accent)}
dl{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:3px 10px;
margin:8px 0 0}
dt{opacity:.65}
dd{margin:0}
.row{display:grid;grid-template-columns:280px minmax(0,1fr);gap:10px;
padding-right:8px;align-items:center}
.label{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.group .label{font-weight:600}
.track{display:block;width:100%;height:20px;overflow:visible}
.group{margin-top:4px}
.today-line{stroke:var(--ink);stroke-width:1;stroke-dasharray:3 2}
.span{fill:var(--ink)}
.over{fill:var(--accent)}
.after{fill:var(--cream);stroke:var(--accent);stroke-width:2}
.axis text{fill:var(--ink);font-size:11px;opacity:.65}
.older{margin:2px 0;font-size:13px}
.older>summary{color:var(--accent);font-weight:600}
@media (max-width:700px){
body{padding:12px}
.bento{grid-template-columns:minmax(0,1fr)}
.card,.focus,.wide{grid-column:1/-1}
.row{grid-template-columns:minmax(0,1fr);gap:0}
.label{white-space:normal}
.group .track,.axis .label{display:none}
}
"""


def esc(text: object) -> str:
    return html.escape(_URL.sub("[link]", str(text)), quote=True)


def _obsidian(path: str, label: str) -> str:
    return f'<a href="obsidian://open?path={quote(path, safe="")}">{esc(label)}</a>'


def _muted(text: str) -> str:
    return f" <span class=muted>({esc(text)})</span>"


def _late(flag: bool) -> str:
    return ' <span class="late">overdue</span>' if flag else ""


def _record_link(item: dict) -> str:
    return _obsidian(item["path"], f"{item['id']} {item['title']}")


def _list(title: str, items: list[str]) -> str:
    """A headed list; what does not fit folds away."""
    if not items:
        return ""
    shown = "".join(f"<li>{i}</li>" for i in items[:SHOWN])
    rest = "".join(f"<li>{i}</li>" for i in items[SHOWN:])
    if rest:
        more = len(items) - SHOWN
        rest = f"<details><summary>{more} more</summary><ul>{rest}</ul></details>"
    return f"<h3>{title} ({len(items)})</h3><ul>{shown}</ul>{rest}"


def _focus(focus: dict) -> str:
    parts = []
    for role, held in focus.items():
        main = role == "primary"
        body = f'<div class="role">{role}</div>'
        size = "primary" if main else "name"
        if not held["project"]:
            ran = held["ran_out"]
            why = _muted(f"{ran['project']} ran out {ran['until']}") if ran else ""
            body += f'<div class="{size}">choose next</div>{why}'
        else:
            until = f"until {held['until']}, " if held["until"] else ""
            body += f'<span class="{size}">{esc(held["project"])}</span>'
            body += _muted(until + held["reason"])
            begin, gate = held["next"], held["gate"]
            # a next step that only repeats the gate below is left out
            if begin and not (gate and begin["text"] == gate["text"]):
                source = "" if begin["source"] == "gate" else _muted(begin["source"])
                body += f"<p><b>Next:</b> {esc(begin['text'])}{source}</p>"
            if gate:
                body += f"<p><b>Gate:</b> {esc(gate['text'])}{_muted(gate['id'])}</p>"
        parts.append(body if main else f'<div class="second">{body}</div>')
    return "".join(parts)


def _todo_link(item: dict) -> str:
    return " " + _obsidian(item["path"], item["note"])


def _due_todos(todos: list[dict], now: dt.date) -> list[str]:
    """Due today or overdue; `todos` come overdue first."""
    return [
        f'<span class="due">{esc(t["text"])} · due {t["due"]}'
        f"{' · overdue' if t['overdue'] else ''}</span>"
        + _muted(t["area"])
        + _todo_link(t)
        for t in todos
        if t["due"] and t["due"] <= now.isoformat()
    ]


def _effort(minutes: int | None) -> str:
    return "" if minutes is None else _muted(f"{minutes} min")


def _spare(todos: list[dict], now: dt.date, hour: int) -> str:
    """Undated to-dos by area, quick ones first. The pick follows the hour, so
    each hourly render names another without any script."""
    undated = [t for t in todos if not t["due"]]
    if not undated:
        return "<p class=muted>Nothing.</p>"
    pick = undated[(now.toordinal() * 24 + hour) % len(undated)]
    body = (
        f'<p class="try"><b>Try this:</b> {esc(pick["text"])}{_muted(pick["area"])}</p>'
    )
    undated.sort(
        key=lambda t: (
            t["area"] == "General",
            t["area"].casefold(),
            t["effort_min"] is None or t["effort_min"] > QUICK_MIN,
        )
    )

    def grouped(items: list[dict]) -> str:
        found: dict[str, str] = {}
        for t in items:
            line = f"<li>{esc(t['text'])}{_effort(t['effort_min'])}{_todo_link(t)}</li>"
            found[t["area"]] = found.get(t["area"], "") + line
        return "".join(f"<h3>{esc(a)}</h3><ul>{v}</ul>" for a, v in found.items())

    body += grouped(undated[:SPARE_SHOWN])
    if rest := undated[SPARE_SHOWN:]:
        body += f"<details><summary>{len(rest)} more</summary>{grouped(rest)}</details>"
    return body


def _today(dated: dict, todos: list[dict], now: dt.date) -> str:
    week, waiting = dated["week"], dated["waiting"]
    habits = []
    for h in week["habits"]:
        if h["done"]:
            continue
        when = "today" if h["when"] == now.isoformat() else h["when"]
        habits.append(
            esc(h["area"]) + _muted(" ".join(filter(None, [when, h["slot"]])))
        )
    actions = [
        esc(a["text"])
        + (f" · due {a['due']}" if a["due"] else "")
        + _late(a["overdue"])
        + f" {_obsidian(a['path'], a['note'])}"
        for a in week["actions"]
    ]
    questions = [_record_link(r) + _muted(r["project"]) for r in waiting["questions"]]
    handoffs = [
        _record_link(r) + _muted(f"to {r['to']}, {r['project']}")
        for r in waiting["handoffs"]
        if r["to"] != "hermes"  # those are on the Hermes card
    ]
    terms = [
        f"{d['date']} · {esc(d['text'])}"
        for d in [*week["dates"], *dated["upcoming"]]
        if d["kind"] != "deadline"  # deadlines are on the timeline
    ]
    parts = "<p>Exam week: hobby habits are paused.</p>" if week["exam_week"] else ""
    parts += _list("To-do due", _due_todos(todos, now))
    parts += _list("Habits due", habits) + _list("PI actions", actions)
    parts += _list("Questions for me", questions) + _list("Open handoffs", handoffs)
    parts += _list("Term and exams", terms)
    parts += "".join(f"<p>{esc(w)}</p>" for w in week["warnings"])
    return parts or "<p class=muted>Nothing.</p>"


def _day(text: str | None) -> dt.date | None:
    return dt.date.fromisoformat(text) if text else None


class _Window:
    """Where a date falls on the timeline, as a percentage of its width."""

    def __init__(self, now: dt.date):
        self.now = now
        self.start = now - dt.timedelta(days=BACK_DAYS)
        self.end = now + dt.timedelta(days=AHEAD_DAYS)

    def at(self, day: dt.date) -> float:
        days = (min(max(day, self.start), self.end) - self.start).days
        return round(100 * days / (self.end - self.start).days, 2)

    def place(self, item: dict) -> str:
        """older | drawn | later | undated"""
        due, start = _day(item["due"]), _day(item["start"])
        if due is None:
            return "undated"
        if due < self.start:
            return "older"
        if due <= self.end:
            return "drawn"
        # due past the right edge: a bar already running still shows
        return "drawn" if start and start <= self.end else "later"

    def today_line(self) -> str:
        x = f"{self.at(self.now)}%"
        return f'<line class="today-line" x1="{x}" x2="{x}" y1="0" y2="100%"/>'


def _shape(item: dict, window: _Window) -> str:
    due, start = _day(item["due"]), _day(item["start"])
    over = " over" if item["overdue"] else ""
    if start and start <= due:
        left = window.at(start)
        width = max(round(window.at(due) - left, 2), 0.6)
        tip = esc(f"{item['title']}: {start} to {due}")
        return (
            f'<rect class="span{over}" x="{left}%" y="6" width="{width}%" '
            f'height="8" rx="3"><title>{tip}</title></rect>'
        )
    if start:
        kind, tip = "after", "committed after due date"
    else:
        note = "" if item.get("kind") == "todo" else ", no start"
        kind, tip = f"span{over}", esc(f"{item['title']}: due {due}{note}")
    return (
        f'<svg x="{window.at(due)}%" y="10" overflow="visible">'
        f'<path class="diamond {kind}" d="M0 -6L6 0L0 6L-6 0Z">'
        f"<title>{tip}</title></path></svg>"
    )


def _row(label: str, marks: str, window: _Window, kind: str = "item") -> str:
    return (
        f'<div class="row {kind}"><div class="label" title="{label}">{label}</div>'
        f'<svg class="track">{window.today_line()}{marks}</svg></div>'
    )


def _axis(window: _Window) -> str:
    marks, day = "", window.start
    while (at := window.at(day)) < 95:
        marks += f'<text x="{at}%" y="14">{day.day} {day:%b}</text>'
        day += dt.timedelta(days=14)
    return (
        '<div class="row axis"><div class="label"></div>'
        f'<svg class="track">{window.today_line()}{marks}</svg></div>'
    )


def _dated_line(item: dict) -> str:
    name = " · ".join(filter(None, [item["id"], item["title"]]))
    return f"<li>{esc(name)} · {item['due'] or 'date unknown'}</li>"


def _folded(summary: str, items: list[dict], css: str = "older") -> str:
    if not items:
        return ""
    lines = "".join(map(_dated_line, items))
    return (
        f'<details class="{css}"><summary>{summary}</summary><ul>{lines}</ul></details>'
    )


def _groups(timeline: list[dict], focus: dict) -> list[tuple[str, list[dict]]]:
    """(project, items): focus projects first, then by name, unassigned last."""
    found: dict[str, tuple[str, list[dict]]] = {}
    for item in timeline:
        name = item["project"] or "No project"
        found.setdefault(name.casefold(), (name, []))[1].append(item)
    held = [(focus[r]["project"] or "").casefold() for r in ("primary", "secondary")]

    def order(key: str) -> tuple:
        rank = held.index(key) if key in held else len(held)
        return (key == "no project", rank, key)

    return [found[key] for key in sorted(found, key=order)]


def _todo_item(item: dict) -> dict:
    """A dated to-do in the shape of a timeline item without a start."""
    return {
        "id": None,
        "title": item["text"],
        "kind": "todo",
        "start": None,
        "due": item["due"],
        "overdue": item["overdue"],
    }


def _timeline(
    timeline: list[dict], focus: dict, todos: list[dict], now: dt.date
) -> str:
    window = _Window(now)
    body, later, undated = "", [], []
    for name, items in _groups(timeline, focus):
        placed: dict[str, list[dict]] = {}
        for item in items:
            placed.setdefault(window.place(item), []).append(item)
        later += placed.get("later", [])
        undated += placed.get("undated", [])
        older, drawn = placed.get("older", []), placed.get("drawn", [])
        if not older and not drawn:
            continue
        body += _row(esc(name), "", window, "group")
        body += _folded(f"{len(older)} older overdue", older)
        body += "".join(_row(esc(i["title"]), _shape(i, window), window) for i in drawn)
    placed = {}
    for item in (_todo_item(t) for t in todos if t["due"]):
        placed.setdefault(window.place(item), []).append(item)
    later += placed.get("later", [])
    older, drawn = placed.get("older", []), placed.get("drawn", [])
    if older or drawn:
        rows = _folded(f"{len(older)} older overdue", older)
        rows += "".join(_row(esc(i["title"]), _shape(i, window), window) for i in drawn)
        if len(older) + len(drawn) > SHOWN:
            count = len(older) + len(drawn)
            body += f'<details class="todos"><summary>To-do ({count})</summary>'
            body += f"{rows}</details>"
        else:
            body += _row("To-do", "", window, "group") + rows
    body = _axis(window) + body if body else "<p class=muted>Nothing dated.</p>"
    body += _folded(f"{len(later)} due after {window.end}", later, "rest")
    body += _folded(f"{len(undated)} with no date", undated, "rest")
    return body


def _rows(area: dict) -> list[tuple[str, str]]:
    """(label, html) pairs of the folded part of a card."""
    left = area["left_off"]
    rows = []
    if "commit" in left:
        c = left["commit"]
        note = f"{c['repo']}, {c['date']}"
        rows.append(("Last commit", esc(c["subject"]) + _muted(note)))
    if "decisions" in left:
        rows.append(("Chat", "<br>".join(map(esc, left["decisions"]["lines"]))))
    if "idea" in left:
        i = left["idea"]
        rows.append(("Active idea", _obsidian(i["path"], f"{i['id']} {i['title']}")))
        rows.append(("Gate", esc(i["gate"] or "none set")))
        rows.append(("Verdict", esc(i["verdict"])))
    if "ledger" in left:
        rows.append(("Last run", esc(left["ledger"])))
    if "note" in left:
        n = left["note"]
        link = _obsidian(n["path"], n["title"])
        rows.append(("Last note", link + _muted(n["date"])))
    return rows


def _begin(area: dict) -> str:
    begin = area["begin"]
    if not begin:
        return ""
    if begin["source"] == "gate":
        return f"<p><b>Where to begin:</b> Gate: {esc(begin['text'])}</p>"
    return (
        f"<p><b>Where to begin:</b> {esc(begin['text'])}{_muted(begin['source'])}</p>"
    )


def _card(area: dict, held: dict) -> str:
    last = area["last_event"] or "no events"
    decision = held["decision"]
    body = f"<h3>Last decision</h3><p>{esc(decision) if decision else 'none'}</p>"
    body += _list("Open ideas", [_record_link(i) for i in held["ideas"]])
    body += _list("Unread papers", [_record_link(p) for p in held["papers"]])
    body += "".join(f'<p class="late">{esc(w)}</p>' for w in area["warnings"])
    more = "".join(f"<dt>{label}</dt><dd>{value}</dd>" for label, value in _rows(area))
    if more:
        body += (
            f"<details><summary>Where you left off</summary><dl>{more}</dl></details>"
        )
    return (
        f'<section class="card {area["status"]}" data-name="{esc(area["name"])}">'
        f'<h2>{esc(area["name"])}<span class="tag status">{area["status"]}</span>'
        f'<span class="tag">{area["kind"]}</span></h2>'
        f'<div class="muted">{last} · {area["events_14d"]} in 14 days</div>'
        f'<div class="summary">{esc(area["summary"])}</div>'
        f"{_begin(area)}{body}</section>"
    )


def _hermes(held: dict) -> str:
    jobs = [_record_link(j) + _muted(j["status"]) for j in held["jobs"]]
    papers = [_record_link(p) + _muted(p["status"]) for p in held["papers"]]
    body = _list("Open jobs", jobs) + _list("Recent papers", papers)
    return body or "<p class=muted>Nothing.</p>"


def _inactive(areas: list[dict]) -> str:
    if not areas:
        return ""
    lines = "".join(
        f'<li data-name="{esc(a["name"])}">{esc(a["name"])}'
        f"{_muted(a['status'] + ', ' + (a['last_event'] or 'no events'))}"
        f"{_begin(a)}</li>"
        for a in areas
    )
    return (
        '<section class="card wide"><details><summary>'
        f"Stalled and cold ({len(areas)})</summary><ul>{lines}</ul></details></section>"
    )


def render(
    areas: list[dict],
    dated: dict,
    focus: dict,
    timeline: list[dict],
    projects: dict[str, dict],
    hermes: dict,
    now: dt.date,
    todos: list[dict],
    hour: int,
) -> str:
    cards = "".join(
        _card(a, projects[a["name"]]) for a in areas if a["name"] in projects
    )
    rest = _inactive([a for a in areas if a["name"] not in projects])
    chart = _timeline(timeline, focus, todos, now)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; style-src 'unsafe-inline'">
<title>HQ</title><style>{CSS}</style></head><body>
<h1>HQ</h1>
<div class=muted>Generated {now.isoformat()} by <code>docket hq</code>. Read-only.</div>
<main class="bento">
<section class="card focus"><h2>Focus</h2>{_focus(focus)}</section>
<section class="card"><h2>Today</h2>{_today(dated, todos, now)}</section>
<section class="card wide"><h2>Timeline</h2>{chart}</section>
<section class="card"><h2>Something to do</h2>{_spare(todos, now, hour)}</section>
{cards}<section class="card"><h2>Hermes</h2>{_hermes(hermes)}</section>
{rest}</main></body></html>
"""


def write_page(path: Path, text: str) -> bool:
    """Atomic write, only when the content differs."""
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return True
