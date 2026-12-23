"""docket hq --summaries: the lab/personal split, the cache and the failures.
Both model clients are mocked in every test. Synthetic fixtures only."""

from __future__ import annotations

import json
import urllib.error

import pytest

from docket import hqsum

from .conftest import days_ago, make_repo

SECRET = "zebra-private-text"


class Recorder:
    def __init__(self) -> None:
        self.local: list[str] = []
        self.cloud: list[str] = []


@pytest.fixture
def calls(monkeypatch) -> Recorder:
    seen = Recorder()

    def local(model: str, prompt: str) -> str:
        seen.local.append(prompt)
        return "local line"

    def cloud(model: str, prompt: str, key: str) -> str:
        assert SECRET not in prompt, "personal text reached the cloud client"
        seen.cloud.append(prompt)
        return '\n"cloud line"\nextra'

    monkeypatch.setattr(hqsum, "call_local", local)
    monkeypatch.setattr(hqsum, "call_cloud", cloud)
    monkeypatch.setenv(hqsum.KEY_ENV, "k")
    return seen


def _note(path, *, share: str = "", text: str = SECRET) -> None:
    extra = f"share: {share}\n" if share else ""
    path.write_text(f"---\ndate: {days_ago(1)}\n{extra}---\n{text}\n")


@pytest.fixture
def world(vault):
    make_repo(vault.projects, vault.root, "alpha").commit("work", days_ago(1))
    _note(vault.personal / "diary.md")
    _note(vault.personal / "open.md", share="cloud", text="publishable words")
    vault.areas = vault.root / "areas.yaml"
    vault.areas.write_text(
        "- {name: Alpha, kind: research, hub: lab, repo: alpha, "
        "notes: ['diary*', 'open*']}\n"
        "- {name: Diary, kind: work, hub: personal, notes: ['diary*']}\n"
        "- {name: Craft, kind: hobby, hub: lab, notes: ['diary*']}\n"
    )
    config = vault.config.read_text()
    vault.config.write_text(f'{config}\n[hq]\nlab_model = "vendor/model"\n')
    vault.page = vault.root / "hub" / "HQ.html"
    return vault


def _run(cli, world, *flags: str) -> str:
    code, out, err = cli("hq", "--areas", str(world.areas), "--summaries", *flags)
    assert code == 0, err
    return out


def test_split(cli, world, calls) -> None:
    _run(cli, world)
    (cloud,) = calls.cloud
    assert "Area: Alpha" in cloud and "work" in cloud
    assert "publishable words" in cloud and "diary" not in cloud
    assert len(calls.local) == 2  # the personal area and the lab-hub hobby
    assert all(SECRET in p for p in calls.local)
    page = world.page.read_text()
    assert "cloud line" in page and "local line" in page


def test_personal_area_never_reaches_a_raising_cloud_client(
    cli, world, calls, monkeypatch
) -> None:
    def raiser(*args):
        raise AssertionError("cloud client called for a personal area")

    monkeypatch.setattr(hqsum, "call_cloud", raiser)
    world.areas.write_text(
        "- {name: Diary, kind: work, hub: personal, notes: ['diary*']}\n"
    )
    assert "1 new" in _run(cli, world)
    assert "local line" in world.page.read_text()


def test_unchanged_areas_make_no_second_call(cli, world, calls) -> None:
    assert "3 new, 0 cached" in _run(cli, world)
    assert "0 new, 3 cached" in _run(cli, world)
    assert (len(calls.cloud), len(calls.local)) == (1, 2)
    _note(world.personal / "diary.md", text=f"{SECRET} changed")
    assert "2 new, 1 cached" in _run(cli, world)
    assert len(calls.cloud) == 1  # the lab area never held the private note


def test_tomorrow_is_not_a_change(cli, world, calls, monkeypatch) -> None:
    _run(cli, world)
    monkeypatch.setenv("DOCKET_TODAY", "2026-09-04")
    assert "0 new, 3 cached" in _run(cli, world)


def test_plain_run_shows_the_cache_and_calls_nothing(cli, world, calls) -> None:
    cli("hq", "--areas", str(world.areas))
    assert not (world.root / hqsum.CACHE_FILE).exists()
    _run(cli, world, "--dry-run")
    assert not calls.local and not calls.cloud
    _run(cli, world)
    cli("hq", "--areas", str(world.areas))
    assert "cloud line" in world.page.read_text()
    assert (len(calls.cloud), len(calls.local)) == (1, 2)


def test_missing_key_still_writes_the_page(cli, world, calls, monkeypatch) -> None:
    monkeypatch.delenv(hqsum.KEY_ENV)
    out = _run(cli, world)
    assert f"no {hqsum.KEY_ENV}" in out and "2 new" in out
    assert not calls.cloud and world.page.is_file()


def test_ollama_down_is_tried_once(cli, world, calls, monkeypatch) -> None:
    tried = []

    def down(model, prompt):
        tried.append(model)
        raise hqsum.Unavailable("Ollama did not answer")

    monkeypatch.setattr(hqsum, "call_local", down)
    out = _run(cli, world)
    assert "skipped: Ollama did not answer" in out
    assert tried == ["gemma4:12b-mlx"] and len(calls.cloud) == 1
    assert world.page.is_file()


def test_a_cloud_model_is_refused_locally(cli, world, calls) -> None:
    config = world.config.read_text()
    world.config.write_text(f'{config}local_model = "gpt-oss:120b-cloud"\n')
    assert "refused" in _run(cli, world)
    assert not calls.local


def test_key_limit_stops_the_cloud_side(monkeypatch) -> None:
    def limit(*args, **kwargs):
        raise urllib.error.HTTPError(hqsum.CLOUD_URL, 403, "limit", {}, None)

    monkeypatch.setattr(hqsum, "_post", limit)
    with pytest.raises(hqsum.Unavailable, match="403"):
        hqsum.call_cloud("m", "p", "k")


def test_local_call_stays_on_this_machine(monkeypatch) -> None:
    seen = {}

    def post(url, payload, headers, timeout, opener):
        seen["url"] = url
        return {"message": {"content": "ok"}}

    monkeypatch.setenv("OLLAMA_HOST", "elsewhere.example:11434")
    monkeypatch.setattr(hqsum, "_post", post)
    assert hqsum.call_local("m", json.dumps("p")) == "ok"
    assert seen["url"].startswith("http://localhost:")


def _chat(world, origin: str) -> None:
    (world.context / "alpha.md").write_text("")
    (world.context / "chat-C0001-x.md").write_text(
        '---\ncategories: "[[Chats]]"\ntype: "[[alpha]]"\ndocket_id: C0001\n'
        f"created: {days_ago(1)}\n{origin}\n---\n\n## Decisions\n\n- quoted line\n"
    )
    world.areas.write_text(
        "- {name: Alpha, kind: research, hub: lab, repo: alpha, anchor: alpha}\n"
    )


@pytest.mark.parametrize(
    "origin",
    [
        "origin: personal:diary.md",
        "origin: personal:diary.md@blob:0123456789abcdef",
        "origin: personal:gone.md",
        "source: ['[[x]]', '{vault}/diary.md']",
        "sources: PERSONAL/diary.md",
        "sources: diary.md",
    ],
)
def test_record_citing_a_private_note_stays_local(cli, world, calls, origin) -> None:
    _chat(world, origin.replace("{vault}", str(world.personal)))
    _run(cli, world)
    (cloud,) = calls.cloud
    assert "quoted line" not in cloud and "Commit" in cloud
    # it still counts as an event
    out = json.loads(cli("hq", "--areas", str(world.areas), "--json")[1])
    assert out["areas"][0]["events"] == 3  # two commits and the record


@pytest.mark.parametrize(
    "origin",
    [
        "origin: personal:open.md",
        "source: '{vault}/open.md'",
        "origin: context:thread-T0001.md@blob:0123456789abcdef",
    ],
)
def test_record_citing_a_shared_note_is_sent(cli, world, calls, origin) -> None:
    _chat(world, origin.replace("{vault}", str(world.personal)))
    _run(cli, world)
    assert "quoted line" in calls.cloud[0]
