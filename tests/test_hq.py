"""docket hq: status boundaries, event sources, the card, the page and the
read-only guarantees. Synthetic fixtures only."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from docket import hq
from docket.config import load_config
from docket.hqsum import Citations, build_prompt

from .conftest import TODAY, Git, days_ago, make_repo, snapshot


@pytest.mark.parametrize(
    ("ages", "is_open", "expected"),
    [
        ([7, 7, 7], False, "hot"),
        ([7, 14, 14], False, "hot"),
        ([7, 14, 15], False, "warm"),  # third event outside 14 days
        ([7, 7], False, "warm"),
        ([8, 8, 8], False, "warm"),
        ([21], False, "warm"),
        ([22], True, "stalled"),
        ([22], False, "cold"),
        ([60], True, "stalled"),
        ([60], False, "cold"),
        ([61], True, "cold"),
        ([], True, "cold"),
        ([-3], False, "warm"),  # a future date counts as today
    ],
)
def test_status_boundaries(ages: list[int], is_open: bool, expected: str) -> None:
    assert hq.status_of([days_ago(n) for n in ages], TODAY, is_open) == expected


def _record(context: Path, name: str, fields: str, body: str = "") -> None:
    (context / f"{name}.md").write_text(f"---\n{fields}---\n{body}")


def _commit(git: Git, path: Path, text: str, age: int, *extra: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    git("add", "-A")
    message = ["-m", path.stem]
    for line in extra:
        message += ["-m", line]
    git("commit", "-q", *message, date=days_ago(age))


@pytest.fixture
def world(vault):
    """Two repos, one record chain, and a personal vault under git."""
    alpha = make_repo(vault.projects, vault.root, "alpha", project_id="alpha")
    (alpha.path / "one.txt").write_text("1")
    alpha("add", "-A")
    alpha("commit", "-q", "-m", "see https://example.com/x", date=days_ago(2))
    _commit(alpha, alpha.path / "two.txt", "2", 3)
    _commit(alpha, alpha.path / "sweep.txt", "s", 0, "Attended: false")
    (alpha.path / "IMPLEMENTATION_PLAN.md").write_text("- [x] done\n- [ ] next step\n")

    beta = make_repo(vault.projects, vault.root, "beta")
    _commit(beta, beta.path / "auto.txt", "a", 1, "Attended: false")

    (vault.context / "alpha.md").write_text("")
    _record(
        vault.context,
        "chat-C0001-x",
        'categories: "[[Chats]]"\ntype: "[[alpha]]"\ndocket_id: C0001\n'
        f"created: {days_ago(4)}\n",
        "\n## Question\n\nq\n\n## Notes used\n\n## Findings\n\n## Decisions\n\n"
        "- keep it small\n\n## Open questions\n\n- which palette?\n",
    )

    mine = Git(vault.personal, vault.root)
    mine("init", "-q")
    for i in range(hq.BULK_FILES + 1):
        (vault.personal / f"bulk-{i}.md").write_text("x")
    (vault.personal / "club.md").write_text("an old note #chess/openings\n")
    mine("add", "-A")
    mine("commit", "-q", "-m", "import", date=days_ago(1))
    _commit(mine, vault.personal / "Running log.md", "ran", 5, "Attended: false")
    _commit(mine, vault.personal / "Running secret.md", "docket: false\n", 0)

    areas = vault.root / "areas.yaml"
    areas.write_text(
        "- {name: Alpha, kind: research, hub: lab, repo: alpha, anchor: alpha}\n"
        "- {name: Beta, kind: research, hub: lab, repo: beta}\n"
        "- {name: Running, kind: hobby, hub: personal, notes: ['Running*']}\n"
        "- {name: Chess, kind: hobby, hub: personal, notes: ['#chess']}\n"
        "- {name: Bulk, kind: hobby, hub: personal, notes: ['bulk-*']}\n"
    )
    vault.areas = areas
    vault.page = vault.root / "hub" / "HQ.html"
    return vault


def _areas(cli, world) -> dict:
    code, out, err = cli("hq", "--areas", str(world.areas), "--json")
    assert code == 0, err
    return {a["name"]: a for a in json.loads(out)["areas"]}


def test_events_and_status(cli, world) -> None:
    found = _areas(cli, world)
    alpha = found["Alpha"]
    assert alpha["status"] == "hot"
    assert alpha["last_event"] == days_ago(2).isoformat()  # not the sweep
    # beta's only attended commit is its first
    assert found["Beta"]["last_event"] == days_ago(10).isoformat()
    # autocommits count for personal notes, the excluded note does not
    assert found["Running"]["last_event"] == days_ago(5).isoformat()
    assert found["Running"]["events"] == 1
    # a bulk commit dates nothing
    assert found["Chess"]["last_event"] is None
    assert found["Bulk"]["status"] == "cold"


def test_uncommitted_note_is_an_event(cli, world) -> None:
    (world.personal / "club.md").write_text("edited #chess\n")
    assert _areas(cli, world)["Chess"]["last_event"] is not None


def test_card(cli, world) -> None:
    alpha = _areas(cli, world)["Alpha"]
    assert alpha["left_off"]["commit"]["subject"] == "see https://example.com/x"
    assert alpha["left_off"]["decisions"]["lines"] == ["keep it small"]
    assert alpha["begin"] == {"source": "plan", "text": "next step"}


def test_begin_order(cli, world) -> None:
    repo = world.projects / "alpha"
    assert _areas(cli, world)["Alpha"]["begin"]["source"] == "plan"
    (repo / "IMPLEMENTATION_PLAN.md").unlink()
    assert _areas(cli, world)["Alpha"]["begin"] == {
        "source": "chat",
        "text": "which palette?",
    }
    common = 'type: "[[alpha]]"\nstatus: "[[Open]]"\n'
    _record(
        world.context,
        "question-Q0001-x",
        f'categories: "[[Questions]]"\n{common}docket_id: Q0001\ntitle: ask\nfor: me\n',
    )
    assert _areas(cli, world)["Alpha"]["begin"]["source"] == "question"
    _record(
        world.context,
        "handoff-H0001-x",
        f'categories: "[[Handoffs]]"\n{common}docket_id: H0001\ntitle: take\n'
        "to: local\n",
    )
    assert _areas(cli, world)["Alpha"]["begin"]["source"] == "handoff"


def test_page(cli, world) -> None:
    before = snapshot(world.context, world.personal, world.projects)
    code, out, err = cli("hq", "--areas", str(world.areas))
    assert code == 0, err
    page = world.page.read_text()
    assert not re.search(r"(?i)https?://", page)
    assert not re.search(r"<(script|img|link|iframe)[^>]+(src|href)=", page)
    assert "default-src 'none'" in page
    assert sorted(re.findall(r'data-name="([^"]+)"', page)) == sorted(
        _areas(cli, world)
    )
    headings = re.findall(r"<h2>([^<]+)</h2>", page)
    assert [h.split(" (")[0] for h in headings] == [
        "Focus",
        "Waiting on you",
        "Today and this week",
        "Hot",
        "Warm",
        "Upcoming",
        "Stalled and Cold",
    ]
    assert snapshot(world.context, world.personal, world.projects) == before
    assert cli("hq", "--areas", str(world.areas))[1].startswith("unchanged")


def test_dry_run_and_json_write_nothing(cli, world) -> None:
    cli("hq", "--areas", str(world.areas), "--dry-run")
    _areas(cli, world)
    assert not world.page.exists()


def test_missing_areas_file(cli, vault) -> None:
    code, _, err = cli("hq")
    assert code == 2
    assert "--draft-areas" in err and len(err.strip().splitlines()) == 1


def test_bad_area_is_refused(cli, world) -> None:
    world.areas.write_text("- {name: A, kind: research, hub: lab, repos: x}\n")
    code, _, err = cli("hq", "--areas", str(world.areas))
    assert code == 2 and "unknown key repos" in err


def test_never_writes_inside_a_vault(cli, world) -> None:
    config = world.config.read_text()
    world.config.write_text(f'{config}\n[hq]\noutput = "{world.personal}/HQ.html"\n')
    code, _, err = cli("hq", "--areas", str(world.areas))
    assert code == 2 and "inside a vault" in err
    assert not (world.personal / "HQ.html").exists()


def test_draft_areas(cli, world) -> None:
    (world.context / "lonely.md").write_text("")
    code, out, err = cli("hq", "--draft-areas")
    assert code == 0, err
    draft = world.root / "hub" / "areas.draft.yaml"
    entries = {a.name: a for a in hq.load_areas(draft)}
    assert entries["alpha"].anchor == "alpha" and entries["alpha"].repos == ("alpha",)
    assert entries["beta"].repos == ("beta",)
    assert entries["lonely"].repos == ()
    assert "Ideas" not in entries and "In Progress" not in entries
    draft.write_text(draft.read_text() + "# edited\n")
    assert cli("hq", "--draft-areas")[0] == 1
    assert draft.read_text().endswith("# edited\n")


def test_no_stdin(world) -> None:
    proc = subprocess.Popen(
        [sys.executable, "-m", "docket", "hq", "--areas", str(world.areas)],
        stdin=subprocess.PIPE,  # open and never written: a read would hang
        stdout=subprocess.DEVNULL,
    )
    try:
        assert proc.wait(timeout=60) == 0
    finally:
        proc.kill()
        proc.stdin.close()


def test_housekeeping_commits_are_not_events(cli, vault) -> None:
    repo = make_repo(vault.projects, vault.root, "gamma", project_id="gamma")
    _commit(repo, repo.path / "work.txt", "w", 6)
    _commit(repo, repo.path / "AGENTS.md", "stanza", 1)
    _commit(repo, repo.path / "sub" / "CLAUDE.md", "stanza", 1)
    areas = vault.root / "areas.yaml"
    areas.write_text("- {name: Gamma, kind: research, hub: lab, repo: gamma}\n")
    vault.areas = areas

    gamma = _areas(cli, vault)["Gamma"]
    assert gamma["left_off"]["commit"]["subject"] == "work"
    assert gamma["last_event"] == days_ago(6).isoformat()
    code, out, _ = cli("state", "gamma", "--json")
    assert code == 0
    assert [c["subject"] for c in json.loads(out)["commits"]] == ["work", "init"]

    cfg = load_config(vault.config)
    sources = hq.Sources(cfg, TODAY)
    hq.build(sources, hq.load_areas(areas))
    prompt = build_prompt(
        hq.load_areas(areas)[0], sources.material["Gamma"], Citations(cfg)
    )
    assert "Commit" in prompt and "AGENTS" not in prompt and "CLAUDE" not in prompt


def test_mixed_merge_and_folder_commits(vault) -> None:
    repo = make_repo(vault.projects, vault.root, "gamma")
    ignore = load_config(vault.config).hq.ignore_paths

    def subjects(pathspec: str = "") -> list[str]:
        return sorted(c.subject for c in hq.commits(repo.path, pathspec, ignore=ignore))

    (repo.path / "AGENTS.md").write_text("a")
    _commit(repo, repo.path / "mixed.txt", "m", 5)
    repo("checkout", "-q", "-b", "side")
    _commit(repo, repo.path / ".gitignore", "x", 4)
    repo("checkout", "-q", "main")
    repo("merge", "-q", "--no-ff", "-m", "merge-housekeeping", "side",
         date=days_ago(3))  # fmt: skip
    repo("commit", "-q", "--allow-empty", "-m", "empty", date=days_ago(3))
    assert subjects() == ["empty", "init", "mixed"]

    # renaming real work to a housekeeping name is still work
    repo("mv", "mixed.txt", ".docket.toml")
    repo("commit", "-q", "-m", "renamed", date=days_ago(2))
    assert "renamed" in subjects()

    # a commit under a folder is judged by everything it changed
    (repo.path / "sub").mkdir()
    (repo.path / "sub" / "AGENTS.md").write_text("a")
    _commit(repo, repo.path / "outside.txt", "o", 1)
    assert subjects("sub") == ["outside"]


def test_ignore_paths_config(cli, vault) -> None:
    repo = make_repo(vault.projects, vault.root, "gamma", project_id="gamma")
    _commit(repo, repo.path / "AGENTS.md", "stanza", 1)
    with vault.config.open("a") as fh:
        fh.write("\n[hq]\nignore_paths = []\n")
    code, out, _ = cli("state", "gamma", "--json")
    assert code == 0
    assert json.loads(out)["commits"][0]["subject"] == "AGENTS"
