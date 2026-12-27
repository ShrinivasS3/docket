"""docket focus and its place in hq, on synthetic projects."""

import json

import pytest

from docket import frontmatter as fm
from tests.conftest import days_ago, snapshot


def _day(monkeypatch, day: str) -> None:
    monkeypatch.setenv("DOCKET_TODAY", day)


def _set(cli, project, role="primary", reason="because", *extra):
    return cli("focus", "set", project, "--role", role, "--reason", reason, *extra)


def _show(cli) -> dict:
    code, out, err = cli("focus", "show", "--json")
    assert code == 0, err
    return json.loads(out)


def _roles(cli) -> tuple:
    view = _show(cli)
    return view["primary"]["project"], view["secondary"]["project"]


@pytest.fixture
def projects(vault):
    for name in ("Alpha", "Beta", "Gamma"):
        (vault.context / f"{name}.md").write_text("")
    return vault


def test_roles_move_and_history_keeps_every_reason(projects, cli):
    assert _set(cli, "Alpha", reason="first")[0] == 0
    assert _roles(cli) == ("Alpha", None)
    _set(cli, "Beta", reason="second")
    assert _roles(cli) == ("Beta", "Alpha")
    code, out, _ = _set(cli, "gamma", reason="third")
    assert "Alpha parked" in out and "Beta moved to secondary" in out
    assert _roles(cli) == ("Gamma", "Beta")
    _set(cli, "Beta", reason="swap")
    assert _roles(cli) == ("Beta", "Gamma")
    _set(cli, "Beta", "secondary", "step down")
    assert _roles(cli) == (None, "Beta")
    history = _show(cli)["history"]
    assert [line.split("reason: ")[1].split(" · ")[0] for line in history] == [
        "first", "second", "third", "swap", "step down",
    ]  # fmt: skip
    assert history[-1].endswith("Gamma parked · primary left empty")
    [record] = projects.context.glob("focus-*.md")
    assert record.name == "focus-F0001-weekly-focus.md"
    fields = fm.load(record.read_text())[0]
    assert fields["categories"] == "[[Focus]]" and fields["secondary"] == "Beta"
    assert cli("check")[0] == 0


def test_expired_role_says_choose_next(projects, cli, monkeypatch):
    _day(monkeypatch, "2026-09-03")
    _set(cli, "Alpha", "primary", "a", "--until", "2026-09-05")
    _set(cli, "Beta")
    _day(monkeypatch, "2026-09-05")  # the last day still counts
    assert _roles(cli) == ("Beta", "Alpha")
    _day(monkeypatch, "2026-09-06")
    view = _show(cli)
    assert view["secondary"]["project"] is None
    assert view["secondary"]["ran_out"] == {"project": "Alpha", "until": "2026-09-05"}
    out = cli("focus", "show")[1]
    assert "secondary: choose next (Alpha ran out 2026-09-05)" in out


def test_expired_primary_does_not_push_out_the_secondary(projects, cli, monkeypatch):
    _day(monkeypatch, "2026-09-03")
    _set(cli, "Alpha")
    _set(cli, "Beta", "primary", "b", "--until", "2026-09-04")
    _day(monkeypatch, "2026-09-10")
    assert _roles(cli) == (None, "Alpha")  # nothing fills it by itself
    assert "Beta parked, its date had passed" in _set(cli, "Gamma")[1]
    assert _roles(cli) == ("Gamma", "Alpha")


def test_reads_and_refusals_write_nothing(projects, cli):
    _set(cli, "Alpha")
    before = snapshot(*projects.roots)
    assert "unchanged" in _set(cli, "alpha")[1]
    assert _set(cli, "Alpah")[0] == 2
    assert _set(cli, "Open")[0] == 2
    assert _set(cli, "Beta", "primary", "r", "--until", days_ago(1).isoformat())[0] == 2
    assert _set(cli, "Beta", "primary", "r", "--until", "soon")[0] == 2
    assert _set(cli, "Beta", "primary", "  ")[0] == 2
    assert _set(cli, "Beta", "primary", "r", "--dry-run")[0] == 0
    assert cli("focus", "show")[0] == 0
    assert snapshot(*projects.roots) == before


def test_hq_holds_focus_next_step_and_gate(projects, cli, repo, monkeypatch):
    vault = projects
    (repo.path / "IMPLEMENTATION_PLAN.md").write_text("- [ ] wire it up\n")
    (vault.context / "idea-testproj-0001-x.md").write_text(
        '---\ncategories: "[[Ideas]]"\ntype: "[[TestProj]]"\n'
        'status: "[[In Progress]]"\ndocket_id: testproj-0001\n'
        "gate: beats the baseline\nverdict: pending\n---\n"
    )
    areas = vault.personal / "areas.yaml"
    areas.write_text(
        "- {name: Test project, kind: research, hub: lab, repo: TestProj,"
        " anchor: TestProj}\n"
    )
    assert _set(cli, "test project", reason="paper due")[0] == 0
    _set(cli, "Alpha", "secondary")
    before = snapshot(*vault.roots)
    code, out, err = cli("hq", "--json")
    assert code == 0, err
    focus = json.loads(out)["focus"]
    assert focus["primary"]["project"] == "TestProj"
    assert focus["primary"]["next"] == {"source": "plan", "text": "wire it up"}
    assert focus["primary"]["gate"] == {
        "id": "testproj-0001",
        "text": "beats the baseline",
    }
    assert focus["secondary"]["project"] == "Alpha"
    assert focus["secondary"]["next"] is None and focus["secondary"]["gate"] is None
    assert cli("hq")[0] == 0
    assert snapshot(*vault.roots) == before  # hq only reads the vaults
    page = (vault.root / "hub" / "HQ.html").read_text()
    assert page.index("<h2>Focus</h2>") < page.index("<h2>Today</h2>")
    assert (
        "<b>Next:</b> wire it up" in page and "<b>Gate:</b> beats the baseline" in page
    )


def test_focus_is_not_an_event_or_a_project(projects, cli):
    _set(cli, "Alpha")
    areas = projects.root / "areas.yaml"
    areas.write_text("- {name: A, kind: research, hub: lab, anchor: Alpha}\n")
    code, out, _ = cli("hq", "--areas", str(areas), "--json")
    assert json.loads(out)["areas"][0]["last_event"] is None
    assert cli("hq", "--draft-areas")[0] == 0
    draft = (projects.root / "hub" / "areas.draft.yaml").read_text()
    assert "name: Focus" not in draft
