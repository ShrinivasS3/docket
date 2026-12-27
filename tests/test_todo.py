"""`docket todo`, `todo add`, and the to-dos of `docket hq`. Synthetic fixtures
only."""

from __future__ import annotations

import datetime as dt
import json
import re

import pytest

from docket import hqpage

from .conftest import TODAY, Git, days_ago, snapshot

PAD = f"""\
- [ ] Sort the sample shelf #Music-Prod ~1.5h
- [x] Finished thing #Alpha due:{days_ago(5)}
- [ ] Return the widget #Alpha due:{days_ago(3)}
- [ ] Book the room due: {TODAY} ~15m
- [ ] Draft the outline #alpha 📅 {days_ago(-12)} ~1h
- [ ] Try the new patch #music-prod ~20m
- [ ] Water the plant #Garden
- [ ] Read one chapter #Alpha ~45m
"""
ORDER = [
    "Return the widget",
    "Book the room",
    "Draft the outline",
    "Try the new patch",
    "Read one chapter",
    "Sort the sample shelf",
    "Water the plant",
]


@pytest.fixture
def world(vault):
    (vault.personal / "Dashboard.md").unlink()
    (vault.personal / "areas.yaml").write_text(
        "- {name: Alpha, kind: research, hub: lab, anchor: TestProj}\n"
        "- {name: Music Prod, kind: hobby, hub: personal}\n"
    )
    vault.pad = vault.personal / "Todo.md"
    vault.pad.write_text(PAD)
    for folder in ("Private", "Journal"):
        (vault.personal / folder).mkdir()
        (vault.personal / folder / "p.md").write_text(
            "---\nkind: todo\n---\n- [ ] SECRET item\n"
        )
    return vault


def _list(cli, *argv: str) -> list[dict]:
    code, out, err = cli("todo", "--json", *argv)
    assert code == 0, err
    return json.loads(out)


def _set_pad(world, name: str) -> None:
    world.config.write_text(world.config.read_text() + f'\n[hq]\ntodo = "{name}"\n')


def test_every_line_parses(cli, world) -> None:
    found = {i["text"]: i for i in _list(cli)}
    got = {
        text: (i["tags"], i["area"], i["due"], i["overdue"], i["effort_min"], i["line"])
        for text, i in found.items()
    }
    assert got == {
        "Sort the sample shelf": (["Music-Prod"], "Music Prod", None, False, 90, 1),
        "Return the widget": (["Alpha"], "Alpha", str(days_ago(3)), True, None, 3),
        "Book the room": ([], "General", str(TODAY), False, 15, 4),
        "Draft the outline": (["alpha"], "Alpha", str(days_ago(-12)), False, 60, 5),
        "Try the new patch": (["music-prod"], "Music Prod", None, False, 20, 6),
        "Water the plant": (["Garden"], "General", None, False, None, 7),
        "Read one chapter": (["Alpha"], "Alpha", None, False, 45, 8),
    }
    assert [i["text"] for i in _list(cli)] == ORDER
    assert found["Book the room"]["note"] == "Todo"


def test_todo_notes_and_frontmatter_lines(cli, world) -> None:
    (world.personal / "extra.md").write_text(
        "---\nkind: todo\n---\n\n```\n- [ ] in code\n```\n## Any\n- [ ] Extra\n"
    )
    (world.personal / "plain.md").write_text("- [ ] not a to-do note\n")
    found = {i["text"]: i for i in _list(cli)}
    assert set(found) == {*ORDER, "Extra"}
    assert found["Extra"]["line"] == 9


def test_filters(cli, world) -> None:
    assert [i["text"] for i in _list(cli, "--area", "music prod")] == [
        "Try the new patch",
        "Sort the sample shelf",
    ]
    assert [i["text"] for i in _list(cli, "--max", "20")] == [
        "Book the room",
        "Try the new patch",
    ]
    assert [i["text"] for i in _list(cli, "--due")] == ORDER[:3]


def test_reading_writes_nothing(cli, world) -> None:
    before = snapshot(*world.roots)
    for argv in (("todo",), ("hq", "--json")):
        code, out, err = cli(*argv)
        assert code == 0, err
        assert "SECRET" not in out
    assert snapshot(*world.roots) == before
    report = json.loads(out)
    assert list(report)[-1] == "todos"
    assert [t["text"] for t in report["todos"]] == ORDER


def test_add_appends_one_line(cli, world) -> None:
    held = world.pad.read_bytes()
    before = snapshot(world.root)
    code, out, err = cli(
        "todo", "add", "Call back", "--due", "2026-09-10",
        "--tag", "Music Prod", "--effort", "15m",
    )  # fmt: skip
    assert code == 0, err
    line = "- [ ] Call back #Music-Prod ~15m due:2026-09-10"
    assert out.strip() == line
    assert world.pad.read_bytes() == held + f"{line}\n".encode()
    after = snapshot(world.root)
    assert [p for p in after if after[p] != before.get(p)] == [
        f"{world.root.name}/personal/Todo.md"
    ]
    assert _list(cli, "--area", "Music Prod")[0]["text"] == "Call back"


@pytest.mark.parametrize(
    ("held", "expected"),
    [
        (b"- [ ] a", b"- [ ] a\n- [ ] b\n"),
        (b"- [ ] a\r\n", b"- [ ] a\r\n- [ ] b\r\n"),
        (None, b"- [ ] b\n"),
    ],
)
def test_add_keeps_the_bytes(cli, world, held, expected) -> None:
    world.pad.unlink()
    if held is not None:
        world.pad.write_bytes(held)
    code, _, err = cli("todo", "add", "b", "--open")
    assert code == 0, err
    assert world.pad.read_bytes() == expected


@pytest.mark.parametrize(
    "argv",
    [
        ("x",),
        ("x", "--open", "--due", "2026-09-10"),
        ("x", "--due", "2026-02-30"),
        ("x", "--due", "20260910"),
        ("x", "--open", "--effort", "soon"),
        ("x", "--open", "--effort", "0m"),
        ("x\ny", "--open"),
        ("x\n", "--open"),
        (" ", "--open"),
        ("- [ ] x", "--open"),
        ("[x] x", "--open"),
        ("x due:2026-09-10", "--open"),
        ("x", "--open", "--tag", "!!"),
    ],
)
def test_add_refuses(cli, world, argv) -> None:
    before = snapshot(*world.roots)
    code, _, err = cli("todo", "add", *argv)
    assert code != 0 and "Nothing written" in err
    assert snapshot(*world.roots) == before


@pytest.mark.parametrize(
    "flags", [("--json",), ("--due",), ("--max", "5"), ("--area", "Alpha")]
)
def test_add_refuses_list_filters(cli, world, flags) -> None:
    before = snapshot(*world.roots)
    assert cli("todo", *flags, "add", "x", "--open")[0] == 2
    assert snapshot(*world.roots) == before


def test_add_refuses_a_double_dash(cli, world) -> None:
    before = snapshot(*world.roots)
    with pytest.raises(SystemExit):
        cli("todo", "--", "add", "x", "--open")
    assert snapshot(*world.roots) == before


@pytest.mark.parametrize("configured", ["Todo.md", "pads/pad.md"])
def test_to_dos_are_not_evidence_of_work(cli, world, configured: str) -> None:
    pads = world.personal / "pads"
    (world.personal / "areas.yaml").write_text(
        '- {name: Blog, kind: hobby, hub: personal, notes: ["#post"]}\n'
        f"- {{name: Pads, kind: work, hub: personal, folders: [{pads}]}}\n"
    )
    (world.personal / "schedule.yaml").write_text(
        "habits:\n"
        "- {area: Blog, every: week, day: sunday, done_when: note}\n"
        '- {area: Blog, every: month, day: sunday, done_when: {note: "#post"}}\n'
    )
    world.pad.unlink()
    if configured != "Todo.md":
        _set_pad(world, configured)
    pad = world.personal / configured
    pads.mkdir()
    pad.write_text(f"---\ndate: {TODAY}\n---\n- [ ] Write it #post\n")
    other = pads / "later.md"
    other.write_text(f"---\nkind: todo\ndate: {TODAY}\n---\n- [ ] Edit it #post\n")
    git = Git(world.personal, world.root)
    git("init", "-q")
    git("add", configured, "pads/later.md")
    git("commit", "-q", "-m", "to-dos", date=TODAY)

    def seen() -> tuple[dict, list[bool]]:
        code, out, err = cli("hq", "--json")
        assert code == 0, err
        report = json.loads(out)
        areas = {a["name"]: a for a in report["areas"]}
        return areas, [h["done"] for h in report["week"]["habits"]]

    areas, done = seen()
    assert [(a["events"], a["status"]) for a in areas.values()] == [(0, "cold")] * 2
    assert done == [False, False]
    assert areas["Blog"]["left_off"] == {}

    # the same tag in an ordinary note does count
    (world.personal / "post.md").write_text(f"---\ndate: {TODAY}\n---\n#post\n")
    areas, done = seen()
    assert areas["Blog"]["events"] > 0 and done == [True, True]


def test_dry_run(cli, world) -> None:
    before = snapshot(*world.roots)
    code, out, _ = cli("todo", "add", "x", "--open", "--dry-run")
    assert code == 0 and out.strip() == "[dry-run] - [ ] x"
    assert snapshot(*world.roots) == before


@pytest.mark.parametrize(
    "name",
    ["Private/Todo.md", "journal/Todo.md", "../out.md", "areas.yaml", "link.md"],
)
def test_add_refuses_the_path(cli, world, name: str) -> None:
    (world.personal / "link.md").symlink_to(world.personal / "Private" / "p.md")
    _set_pad(world, name)
    before = snapshot(world.root)
    assert cli("todo", "add", "x", "--open")[0] == 1
    assert snapshot(world.root) == before
    assert "SECRET" not in cli("todo")[1]


def test_check_warns_on_a_bad_date(cli, world) -> None:
    fails = [x for x in cli("check")[1].split("\n") if x.startswith("FAIL")]
    world.pad.write_text(PAD + "- [ ] Odd one due:2026-02-30\n")
    lines = cli("check")[1].split("\n")
    assert [x for x in lines if x.startswith("FAIL")] == fails == []
    (warned,) = [x for x in lines if "to-do" in x]
    assert warned.startswith("WARN  Todo:9 ")


def test_page(cli, world) -> None:
    code, _, err = cli("hq")
    assert code == 0, err
    page = (world.root / "hub" / "HQ.html").read_text()
    today = page[page.index("<h2>Today</h2>") : page.index("<h2>Timeline</h2>")]
    assert today.index("Return the widget") < today.index("Book the room")
    assert "Draft the outline" not in today
    chart = page[page.index("<h2>Timeline</h2>") :]
    chart = chart[: chart.index("<h2>Something to do</h2>")]
    assert ">To-do</div>" in chart and '<details class="todos">' not in chart
    assert chart.count('class="diamond ') == 3
    spare = page[page.index("<h2>Something to do</h2>") :]
    spare = spare[: spare.index("</section>")]
    assert "Try this:" in spare and "Book the room" not in spare
    assert spare.index("<h3>Alpha</h3>") < spare.index("<h3>Music Prod</h3>")
    assert spare.index("<h3>Music Prod</h3>") < spare.index("<h3>General</h3>")
    assert not re.search(r"(?i)https?://|<script|<link|<img|@import|url\(", page)


def test_many_dated_fold_and_many_undated_fold(cli, world) -> None:
    world.pad.write_text(
        "".join(f"- [ ] dated{n} due:{days_ago(-n)}\n" for n in range(6))
        + "".join(f"- [ ] spare{n}\n" for n in range(14))
    )
    cli("hq")
    page = (world.root / "hub" / "HQ.html").read_text()
    assert '<details class="todos"><summary>To-do (6)</summary>' in page
    assert "<summary>2 more</summary>" in page


def test_pick_follows_the_hour() -> None:
    todos = [
        {"text": t, "due": None, "area": "General", "effort_min": None, "path": "/p",
         "note": "Todo"}
        for t in ("one", "two", "three")
    ]  # fmt: skip

    def pick(hour: int) -> str:
        return hqpage._spare(todos, dt.date(2026, 9, 3), hour).split("</p>")[0]

    assert pick(9) == pick(9)
    assert len({pick(9), pick(10), pick(11)}) == 3
