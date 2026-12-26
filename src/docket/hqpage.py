"""HQ.html: one self-contained page. Nothing in it loads from the network: styles
and script are inline, the policy meta tag forbids every fetch, and web URLs
found in commit subjects or notes are replaced by "[link]"."""

from __future__ import annotations

import datetime as dt
import html
import re
from pathlib import Path
from urllib.parse import quote

_URL = re.compile(r"(?i)\bhttps?://\S+")

CSS = """
:root{--cream:#F2EFE4;--ink:#2E251E;--accent:#FF8521;--line:#2e251e26}
*{box-sizing:border-box}
body{margin:0 auto;max-width:960px;padding:24px;background:var(--cream);
color:var(--ink);font:15px/1.5 Inter,system-ui,-apple-system,sans-serif}
h1,h2{font-family:'Playfair Display',Georgia,serif;margin:24px 0 8px}
h2{border-bottom:2px solid var(--accent);display:inline-block}
a{color:inherit;text-decoration-color:var(--accent)}
.muted{opacity:.65}
.bar{display:flex;gap:8px;flex-wrap:wrap}
input,select{font:inherit;color:inherit;background:transparent;
border:1px solid var(--line);border-radius:6px;padding:6px 10px}
input{flex:1;min-width:200px}
.card{border:1px solid var(--line);border-radius:8px;margin:8px 0;padding:10px 14px}
.card>summary{cursor:pointer}
.name{font-weight:600}
.tag{font-size:12px;border:1px solid var(--line);border-radius:99px;padding:0 8px;
margin-left:6px}
.hot .tag.status{background:var(--accent);border-color:var(--accent)}
.warm .tag.status{border-color:var(--accent)}
dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 14px;margin:10px 0 0}
dt{opacity:.65}
dd{margin:0;overflow-wrap:anywhere}
.rest>summary{cursor:pointer}
.rest h2{margin:0}
h3{font-size:14px;margin:12px 0 4px}
ul{margin:0;padding-left:20px}
.done{opacity:.55}
.late{color:var(--accent);font-weight:600}
[hidden]{display:none}
"""

JS = """
const q=document.getElementById('q'),kind=document.getElementById('kind'),
hub=document.getElementById('hub');
function apply(){
  const text=q.value.toLowerCase();
  for(const c of document.querySelectorAll('.card')){
    c.hidden=(kind.value&&c.dataset.kind!==kind.value)||
      (hub.value&&c.dataset.hub!==hub.value)||
      !c.textContent.toLowerCase().includes(text);
  }
  if(text) document.querySelector('.rest').open=true;
}
for(const e of [q,kind,hub]) e.addEventListener('input',apply);
"""


def esc(text: object) -> str:
    return html.escape(_URL.sub("[link]", str(text)), quote=True)


def _obsidian(path: str, label: str) -> str:
    return f'<a href="obsidian://open?path={quote(path, safe="")}">{esc(label)}</a>'


def _muted(text: str) -> str:
    return f" <span class=muted>({esc(text)})</span>"


def _rows(area: dict) -> list[tuple[str, str]]:
    """(label, html) pairs of a card."""
    left, begin = area["left_off"], area["begin"]
    rows = []
    from_gate = bool(begin) and begin["source"] == "gate"
    if from_gate:
        rows.append(("Where to begin", "Gate: " + esc(begin["text"])))
    elif begin:
        rows.append(("Where to begin", esc(begin["text"]) + _muted(begin["source"])))
    if "commit" in left:
        c = left["commit"]
        note = f"{c['repo']}, {c['date']}"
        rows.append(("Last commit", esc(c["subject"]) + _muted(note)))
    if "decisions" in left:
        rows.append(("Decisions", "<br>".join(map(esc, left["decisions"]["lines"]))))
    if "idea" in left:
        i = left["idea"]
        rows.append(("Active idea", _obsidian(i["path"], f"{i['id']} {i['title']}")))
        if not from_gate:
            rows.append(("Gate", esc(i["gate"] or "none set")))
        rows.append(("Verdict", esc(i["verdict"])))
    if "ledger" in left:
        rows.append(("Last run", esc(left["ledger"])))
    if "note" in left:
        n = left["note"]
        link = _obsidian(n["path"], n["title"])
        rows.append(("Last note", link + _muted(n["date"])))
    rows += [("Warning", esc(w)) for w in area["warnings"]]
    return rows


def _card(area: dict) -> str:
    last = area["last_event"] or "no events"
    body = "".join(f"<dt>{label}</dt><dd>{value}</dd>" for label, value in _rows(area))
    return (
        f'<details class="card {area["status"]}" data-name="{esc(area["name"])}" '
        f'data-kind="{area["kind"]}" data-hub="{area["hub"]}"'
        f"{' open' if area['status'] == 'hot' else ''}>"
        f'<summary><span class="name">{esc(area["name"])}</span>'
        f'<span class="tag status">{area["status"]}</span>'
        f'<span class="tag">{area["kind"]}</span>'
        f'<span class="tag">{area["hub"]}</span> '
        f'<span class="muted">{last} · {area["events_14d"]} in 14 days</span>'
        f'<div class="summary">{esc(area["summary"])}</div></summary>'
        f"<dl>{body}</dl></details>"
    )


def _select(name: str, label: str, values: list[str]) -> str:
    options = "".join(f"<option>{v}</option>" for v in values)
    return (
        f'<select id="{name}" aria-label="{label}">'
        f'<option value="">{label}</option>{options}</select>'
    )


def _list(title: str, items: list[str]) -> str:
    if not items:
        return ""
    return f"<h3>{title} ({len(items)})</h3><ul>{''.join(items)}</ul>"


def _late(flag: bool) -> str:
    return ' <span class="late">overdue</span>' if flag else ""


def _waiting(waiting: dict) -> str:
    def row(item: dict, extra: str) -> str:
        link = _obsidian(item["path"], f"{item['id']} {item['title']}")
        return f"<li>{link}{_muted(extra)}</li>"

    parts = _list(
        "Open handoffs",
        [row(r, f"to {r['to']}, {r['project']}") for r in waiting["handoffs"]],
    )
    parts += _list(
        "Questions for me", [row(r, r["project"]) for r in waiting["questions"]]
    )
    parts += _list("Overdue gates", [row(r, f"{r['days']}d") for r in waiting["gates"]])
    return parts or "<p class=muted>Nothing.</p>"


def _date_row(item: dict) -> str:
    when = item["date"] or "date unknown"
    return f"<li>{when} · {esc(item['text'])}{_late(item['overdue'])}</li>"


def _week(week: dict) -> str:
    habits = [
        f'<li class="{"done" if h["done"] else "due"}">{esc(h["area"])}'
        f"{_muted(' '.join(filter(None, [h['when'], h['slot']])))} "
        f"<b>{'done' if h['done'] else 'due'}</b></li>"
        for h in week["habits"]
    ]
    actions = [
        f"<li>{esc(a['text'])}"
        + (f" · due {a['due']}" if a["due"] else "")
        + _late(a["overdue"])
        + f" {_obsidian(a['path'], a['note'])}</li>"
        for a in week["actions"]
    ]
    parts = "<p>Exam week: hobby habits are paused.</p>" if week["exam_week"] else ""
    parts += _list("Habits", habits) + _list("PI actions", actions)
    parts += _list("Deadlines and dates", [_date_row(d) for d in week["dates"]])
    parts += "".join(f"<p>{esc(w)}</p>" for w in week["warnings"])
    return parts or "<p class=muted>Nothing.</p>"


def _focus(focus: dict) -> str:
    rows = []
    for role, held in focus.items():
        if not held["project"]:
            ran = held["ran_out"]
            why = _muted(f"{ran['project']} ran out {ran['until']}") if ran else ""
            rows.append(f"<dt>{role.title()}</dt><dd>choose next{why}</dd>")
            continue
        until = f"until {held['until']}, " if held["until"] else ""
        text = f'<span class="name">{esc(held["project"])}</span>'
        text += _muted(until + held["reason"])
        if begin := held["next"]:
            source = "" if begin["source"] == "gate" else _muted(begin["source"])
            text += f"<br>Next: {esc(begin['text'])}{source}"
        if gate := held["gate"]:
            text += f"<br>Gate: {esc(gate['text'])}{_muted(gate['id'])}"
        rows.append(f"<dt>{role.title()}</dt><dd>{text}</dd>")
    return f"<dl>{''.join(rows)}</dl>"


def render(areas: list[dict], dated: dict, focus: dict, now: dt.date) -> str:
    def cards(*statuses: str) -> str:
        found = [_card(a) for a in areas if a["status"] in statuses]
        return "".join(found) or "<p class=muted>None.</p>"

    upcoming = "".join(_date_row(d) for d in dated["upcoming"])
    upcoming = f"<ul>{upcoming}</ul>" if upcoming else "<p class=muted>Nothing.</p>"
    rest = sum(1 for a in areas if a["status"] in ("stalled", "cold"))
    kinds = sorted({a["kind"] for a in areas})
    hubs = sorted({a["hub"] for a in areas})
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>HQ</title><style>{CSS}</style></head><body>
<h1>HQ</h1>
<p class=muted>Generated {now.isoformat()} by <code>docket hq</code>. Read-only.</p>
<div class="bar"><input id="q" type="search" placeholder="Search" aria-label="Search">
{_select("kind", "All kinds", kinds)}{_select("hub", "All hubs", hubs)}</div>
<section><h2>Focus</h2>{_focus(focus)}</section>
<section><h2>Waiting on you</h2>{_waiting(dated["waiting"])}</section>
<section><h2>Today and this week</h2>{_week(dated["week"])}</section>
<section><h2>Hot</h2>{cards("hot")}</section>
<section><h2>Warm</h2>{cards("warm")}</section>
<section><h2>Upcoming</h2>{upcoming}</section>
<details class="rest"><summary><h2>Stalled and Cold ({rest})</h2></summary>
{cards("stalled", "cold")}</details>
<script>{JS}</script></body></html>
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
