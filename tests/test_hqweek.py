"""docket hq, milestone 2: habits, PI actions, deadlines, upcoming and what is
waiting. Synthetic fixtures only. TODAY is Thursday 2026-09-03."""

from __future__ import annotations

import datetime as dt
import json

import pytest

from docket import hqweek

from .conftest import TODAY, set_mtime

OLD = dt.date(2026, 1, 1)
PI_NOTE = """---
kind: pi-meeting
---
## Notes

- [ ] not an action

## Actions

- [ ] send the draft (due 2026-09-04)
- [x] book the room
### Later
- [ ] read the paper

## Next

- [ ] not an action either
"""

SCHEDULE = """
term:
  start: 2026-09-21
  exams: [{start: 2026-09-28, end: 2026-10-02}]
habits:
  - {area: Running, every: week, day: sat, slot: morning, done_when: note}
  - {area: Reading, every: week, day: fri, done_when: {note: 'books*'}}
reviews: []
pi_meeting: {note_template: x, actions_heading: Actions}
"""


@pytest.fixture
def world(vault):
    (vault.personal / "meeting.md").write_text(PI_NOTE)
    (vault.personal / "run.md").write_text(f"---\ndate: {TODAY}\n---\n")
    (vault.personal / "books.md").write_text("---\ndate: 2026-08-01\n---\n")
    vault.areas = vault.root / "areas.yaml"
    vault.areas.write_text(
        "- {name: Running, kind: hobby, hub: personal, notes: ['run*']}\n"
        "- {name: Reading, kind: course, hub: personal}\n"
    )
    (vault.personal / "schedule.yaml").write_text(SCHEDULE)
    # outside git a file's mtime is an event too; keep it out of the way
    for path in vault.personal.glob("*.md"):
        set_mtime(path, OLD)
    return vault


def _report(cli, world) -> dict:
    code, out, err = cli("hq", "--areas", str(world.areas), "--json")
    assert code == 0, err
    return json.loads(out)


def _record(world, name: str, fields: str) -> None:
    (world.context / f"{name}.md").write_text(f"---\n{fields}---\n")


def test_habits_and_actions(cli, world) -> None:
    week = _report(cli, world)["week"]
    assert (week["start"], week["end"]) == ("2026-08-31", "2026-09-06")
    assert {h["area"]: h["done"] for h in week["habits"]} == {
        "Running": True,
        "Reading": False,  # its note is from August
    }
    assert [(a["text"], a["due"]) for a in week["actions"]] == [
        ("send the draft", "2026-09-04"),
        ("read the paper", None),
    ]


def test_ticked_action_leaves_on_the_next_run(cli, world) -> None:
    cli("hq", "--areas", str(world.areas))
    page = world.root / "hub" / "HQ.html"
    assert "send the draft" in page.read_text()
    note = world.personal / "meeting.md"
    note.write_text(PI_NOTE.replace("- [ ] send", "- [x] send"))
    cli("hq", "--areas", str(world.areas))
    assert "send the draft" not in page.read_text()
    assert "read the paper" in page.read_text()


def test_exam_week_pauses_hobby_habits(cli, world, monkeypatch) -> None:
    monkeypatch.setenv("DOCKET_TODAY", "2026-09-30")
    week = _report(cli, world)["week"]
    assert week["exam_week"]
    assert [h["area"] for h in week["habits"]] == ["Reading"]


def test_monthly_and_week_of_month(cli, world) -> None:
    (world.personal / "schedule.yaml").write_text(
        "habits:\n"
        "  - {area: Reading, every: month, day: mon, done_when: {note: 'run*'}}\n"
        "  - {area: Running, every: month, weeks: [1], day: thu}\n"
        "  - {area: Running, every: month, weeks: [3], day: thu}\n"
        "  - {area: Nobody, every: week, day: mon}\n"
    )
    week = _report(cli, world)["week"]
    assert [(h["area"], h["when"], h["done"]) for h in week["habits"]] == [
        ("Running", "2026-09-03", True),
        ("Reading", "this month", True),
    ]
    assert week["warnings"] == ["habit names an unknown area: Nobody"]


def test_deadlines_and_upcoming(cli, world) -> None:
    rows = [
        ("Missed", "2026-08-20"),
        ("Friday", "2026-09-04"),
        ("Sunday", "2026-09-06"),
        ("Monday", "2026-09-07"),
        ("Day30", "2026-10-03"),
        ("Day31", "2026-10-04"),
    ]
    text = "".join(f"- {{venue: {v}, date: {d}}}\n" for v, d in rows)
    text += "- {venue: Closed, date: 2026-09-04, status: done}\n"
    (world.context / "deadlines.yaml").write_text(text)
    report = _report(cli, world)
    assert [d["text"] for d in report["week"]["dates"]] == [
        "Missed",
        "Friday",
        "Sunday",
    ]
    assert report["week"]["dates"][0]["overdue"]
    assert [(d["date"], d["text"]) for d in report["upcoming"]] == [
        ("2026-09-07", "Monday"),
        ("2026-09-21", "Term starts"),
        ("2026-09-28", "Exams to 2026-10-02"),
        ("2026-10-03", "Day30"),
    ]


def test_waiting_counts_match_the_hub_brief(cli, world) -> None:
    common = 'status: "[[Open]]"\ntype: "[[TestProj]]"\n'
    for n in (1, 2, 3):
        _record(
            world,
            f"handoff-H000{n}",
            f'categories: "[[Handoffs]]"\n{common}docket_id: H000{n}\nto: cc\n',
        )
    for n, audience in ((1, "me"), (2, "claude")):
        _record(
            world,
            f"question-Q000{n}",
            f'categories: "[[Questions]]"\n{common}docket_id: Q000{n}\n'
            f"for: {audience}\n",
        )
    _record(
        world,
        "idea-x",
        'categories: "[[Ideas]]"\ndocket_id: x-0001\nverdict: pending\n'
        "gate_date: 2026-09-01\n",
    )
    waiting = _report(cli, world)["waiting"]
    brief = cli("brief", "--hub")[1]
    for label, key, count in (
        ("Open handoffs", "handoffs", 3),
        ("Questions for me", "questions", 1),
        ("Overdue gates", "gates", 1),
    ):
        assert f"{label}: {count}\n" in brief
        assert len(waiting[key]) == count


@pytest.mark.parametrize("key", ["created", "date", "updated"])
def test_note_frontmatter_dates_are_events(cli, world, key) -> None:
    (world.personal / "run.md").write_text(f"---\n{key}: 2026-08-30T09:00\n---\n")
    set_mtime(world.personal / "run.md", OLD)
    running = {a["name"]: a for a in _report(cli, world)["areas"]}["Running"]
    assert running["last_event"] == "2026-08-30"


def test_a_future_note_date_is_not_an_event(cli, world) -> None:
    later = TODAY + dt.timedelta(days=3)
    (world.personal / "run.md").write_text(f"---\ndate: {later}\n---\n")
    set_mtime(world.personal / "run.md", OLD)
    areas = {a["name"]: a for a in _report(cli, world)["areas"]}
    assert areas["Running"]["last_event"] == OLD.isoformat()


def test_begin_falls_back_to_the_gate(cli, world) -> None:
    (world.context / "game.md").write_text("")
    _record(
        world,
        "idea-game",
        'categories: "[[Ideas]]"\ntype: "[[game]]"\nstatus: "[[In Progress]]"\n'
        "docket_id: game-0001\ngate: beats the baseline\n",
    )
    world.areas.write_text("- {name: G, kind: research, hub: lab, anchor: game}\n")
    area = _report(cli, world)["areas"][0]
    assert area["begin"] == {"source": "gate", "text": "beats the baseline"}
    cli("hq", "--areas", str(world.areas))
    page = (world.root / "hub" / "HQ.html").read_text()
    assert "Gate: beats the baseline" in page
    assert page.count("beats the baseline") == 1


@pytest.mark.parametrize(
    "bad",
    [
        {"habit": []},
        {"habits": [{"area": "a", "every": "day", "day": "mon"}]},
        {"habits": [{"area": "a", "every": "week", "day": "mon", "done_when": "x"}]},
        {"term": {"exams": [["2026-10-02", "2026-09-28"]]}},
    ],
)
def test_bad_schedule_is_refused(bad) -> None:
    with pytest.raises(hqweek.DocketError):
        hqweek.parse_schedule(bad, "schedule.yaml")
