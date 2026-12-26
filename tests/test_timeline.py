"""The `timeline` of `docket hq --json` and check's deadline rules. Synthetic
fixtures only."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from .conftest import Git, days_ago, snapshot


def _entry(venue: str, due: int, extra: str = "") -> str:
    return f"- venue: {venue}\n  date: {days_ago(-due)}\n{extra}"


@pytest.fixture
def world(vault):
    """Four deadlines: a start field, one committed earlier, one not yet
    committed, and a committed assignment."""
    git = Git(vault.context, vault.root)
    git("init", "-q")
    git("symbolic-ref", "HEAD", "refs/heads/main")
    path = vault.context / "deadlines.yaml"
    first = _entry("Fielded", 10, f"  start: {days_ago(3)}\n") + _entry("Committed", 20)
    path.write_text(first)
    git("add", "-A")
    git("commit", "-q", "-m", "two", date=days_ago(12))
    second = first + _entry(
        "Homework", 5, "  type: assignment\n  course: XX100\n  for: [TestProj]\n"
    )
    path.write_text(second)
    git("add", "-A")
    git("commit", "-q", "-m", "three", date=days_ago(8))
    path.write_text(second + _entry("Uncommitted", 30))
    vault.deadlines, vault.git = path, git
    vault.areas = vault.root / "areas.yaml"
    vault.areas.write_text(
        "- {name: Test, kind: research, hub: lab, anchor: TestProj}\n"
    )
    return vault


def _timeline(cli, world) -> dict:
    code, out, err = cli("hq", "--areas", str(world.areas), "--json")
    assert code == 0, err
    return {i["title"]: i for i in json.loads(out)["timeline"]}


def test_start_and_source(cli, world) -> None:
    before = snapshot(world.context)
    found = _timeline(cli, world)
    assert {t: (i["start"], i["start_source"]) for t, i in found.items()} == {
        "Fielded": (days_ago(3).isoformat(), "field"),
        "Committed": (days_ago(12).isoformat(), "git"),
        "Homework": (days_ago(8).isoformat(), "git"),
        "Uncommitted": (None, "none"),
    }
    homework = found["Homework"]
    assert (homework["type"], homework["course"]) == ("assignment", "XX100")
    assert (homework["project"], homework["kind"]) == ("TestProj", "deadline")
    assert found["Fielded"]["type"] == "deadline"
    assert list(found) == ["Homework", "Fielded", "Committed", "Uncommitted"]
    assert snapshot(world.context) == before


def test_closed_dropped_missed_overdue(cli, world) -> None:
    world.deadlines.write_text(
        _entry("Missed", -2) + _entry("Closed", 2, "  status: done\n")
    )
    found = _timeline(cli, world)
    assert list(found) == ["Missed"]
    assert found["Missed"]["overdue"] is True


def test_gates_and_focus(cli, world) -> None:
    world.deadlines.unlink()
    (world.context / "idea-t-0001-x.md").write_text(
        '---\ncategories: "[[Ideas]]"\ntype: "[[TestProj]]"\n'
        'status: "[[In Progress]]"\ndocket_id: t-0001\ntitle: a gate\n'
        f"gate: it holds\nverdict: pending\ngate_date: {days_ago(-7)}\n---\n"
    )
    code, _, err = cli(
        "focus", "set", "TestProj", "--role", "primary", "--reason", "r",
        "--until", days_ago(-4).isoformat(),
    )  # fmt: skip
    assert code == 0, err
    found = _timeline(cli, world)
    gate, held = found["a gate"], found["primary focus: TestProj"]
    assert (gate["id"], gate["kind"], gate["start_source"]) == (
        "t-0001",
        "gate",
        "none",
    )
    assert gate["due"] == days_ago(-7).isoformat()
    assert (held["kind"], held["start"], held["due"]) == (
        "focus",
        days_ago(0).isoformat(),
        days_ago(-4).isoformat(),
    )


def _fails(cli) -> list[str]:
    return [line for line in cli("check")[1].split("\n") if line.startswith("FAIL")]


def test_check_accepts_the_new_fields(cli, world) -> None:
    assert _fails(cli) == []


@pytest.mark.parametrize(
    ("extra", "said"),
    [
        ("  type: homework\n", "unknown type 'homework'"),
        ("  start: soon\n", "bad start: 'soon'"),
        ("  start: 2026-02-30\n", "bad start: '2026-02-30'"),
    ],
)
def test_check_fails_once(cli, world, extra: str, said: str) -> None:
    Path(world.deadlines).write_text(_entry("Bad", 3, extra))
    (line,) = _fails(cli)
    assert line.startswith("FAIL  deadlines.yaml:") and said in line
