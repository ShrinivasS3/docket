"""Model routing and the secret scan. Only the HTTP post is mocked, so the scan,
the payload and the routing all run. Synthetic fixtures only."""

from __future__ import annotations

import pytest

from docket import hqsum, secretscan
from docket.config import DocketError, load_config

from .conftest import days_ago, make_repo

SHARE = "shareable-walrus-words"
PRIVATE = "private-zebra-words"
FAKE_KEY = "sk-" + "FAKE" + "0" * 20  # obviously not a key


@pytest.fixture
def sent(monkeypatch) -> list[tuple[str, dict]]:
    seen: list[tuple[str, dict]] = []

    def post(url, payload, headers, timeout, opener):
        seen.append((url, payload))
        if url == hqsum.CLOUD_URL:
            return {"choices": [{"message": {"content": "cloud line"}}]}
        return {"message": {"content": "local line"}}

    monkeypatch.setattr(hqsum, "_post", post)
    monkeypatch.setenv(hqsum.KEY_ENV, "k")
    return seen


def _note(path, text: str, share: str = "") -> None:
    path.parent.mkdir(exist_ok=True)
    extra = f"share: {share}\n" if share else ""
    path.write_text(f"---\ndate: {days_ago(1)}\n{extra}---\n{text}\n")


@pytest.fixture
def world(vault):
    make_repo(vault.projects, vault.root, "alpha").commit("work", days_ago(1))
    _note(vault.personal / "plain.md", SHARE)
    _note(vault.personal / "Private" / "deep.md", PRIVATE, share="cloud")
    _note(vault.personal / "Journal" / "day.md", PRIVATE)
    _note(vault.personal / "keys.md", f"the key is {FAKE_KEY} ok")
    vault.areas = vault.root / "areas.yaml"
    vault.areas.write_text(
        "- {name: Diary, kind: work, hub: personal, "
        "notes: ['plain*', 'Private/*', 'Journal/*']}\n"
        "- {name: Leaky, kind: hobby, hub: lab, notes: ['keys*']}\n"
        "- {name: Alpha, kind: research, hub: lab, repo: alpha, "
        "anchor: alpha, notes: ['Private/*']}\n"
    )
    vault.page = vault.root / "hub" / "HQ.html"
    return vault


def _opt_in(world, value: str = "cloud", extra: str = "") -> None:
    text = world.config.read_text()
    world.config.write_text(f'{text}\n[privacy]\npersonal = "{value}"\n{extra}')


def _run(cli, world) -> tuple[str, str]:
    code, out, err = cli("hq", "--areas", str(world.areas), "--summaries")
    assert code == 0, err
    return out, err


def _cloud(sent) -> list[dict]:
    return [payload for url, payload in sent if url == hqsum.CLOUD_URL]


def _text(payloads: list[dict]) -> str:
    return "\n".join(p["messages"][0]["content"] for p in payloads)


def test_cloud_mode_sends_shareable_text_only(cli, world, sent) -> None:
    _opt_in(world)
    _, err = _run(cli, world)
    payloads = _cloud(sent)
    assert SHARE in _text(payloads)
    assert PRIVATE not in _text(payloads)
    assert FAKE_KEY not in _text(payloads)
    assert err.splitlines() == [
        "blocked: Leaky: secret scan rule 'sk- key'; nothing sent"
    ]
    assert len(payloads) == 2 and len(sent) == 2  # nothing went to Ollama either
    assert all(p["provider"] == {"zdr": True} for p in payloads)
    assert {p["model"] for p in payloads} == {"google/gemma-4-31b-it"}
    assert "cloud line" in world.page.read_text()


def test_local_mode_sends_no_personal_text(cli, world, sent) -> None:
    _run(cli, world)
    payloads = _cloud(sent)
    assert len(payloads) == 1  # the lab area, from its commit
    assert SHARE not in _text(payloads) and PRIVATE not in _text(payloads)
    local = _text([p for url, p in sent if url == hqsum.LOCAL_URL])
    assert PRIVATE in local and SHARE in local


def test_lab_model_overrides_the_lab_side_only(cli, world, sent) -> None:
    _opt_in(world, extra='[hq]\nlab_model = "vendor/lab"\n')
    _run(cli, world)
    models = {p["messages"][0]["content"].split("Area: ")[1][:5]: p["model"]
              for p in _cloud(sent)}  # fmt: skip
    assert models == {"Diary": "google/gemma-4-31b-it", "Alpha": "vendor/lab"}


@pytest.mark.parametrize(("mode", "allowed"), [("local", False), ("cloud", True)])
def test_lab_area_notes_follow_the_privacy_mode(cli, world, sent, mode, allowed):
    world.areas.write_text(
        "- {name: Alpha, kind: research, hub: lab, repo: alpha, "
        "notes: ['plain*', 'Private/*']}\n"
    )
    _opt_in(world, mode)
    _run(cli, world)
    cloud = _text(_cloud(sent))
    assert (SHARE in cloud) is allowed and PRIVATE not in cloud


@pytest.mark.parametrize("mode", ["local", "cloud"])
@pytest.mark.parametrize(
    ("origin", "sent_in_cloud_mode"),
    [
        ("origin: personal:Private/deep.md", False),
        ("origin: personal:private/DEEP.md", False),
        ("source: '[[deep]]'", False),
        ("source: '[[Journal/day]]'", False),
        ("origin: personal:gone.md", False),
        ("origin: personal:plain.md", True),
    ],
)
def test_records_follow_their_citations(
    cli, world, sent, mode, origin, sent_in_cloud_mode
) -> None:
    (world.context / "diary.md").write_text("")
    (world.context / "chat-C0001-x.md").write_text(
        '---\ncategories: "[[Chats]]"\ntype: "[[diary]]"\ndocket_id: C0001\n'
        f"created: {days_ago(1)}\n{origin}\n---\n\n## Decisions\n\n- quoted line\n"
    )
    world.areas.write_text(
        "- {name: Diary, kind: work, hub: personal, anchor: diary, notes: ['plain*']}\n"
    )
    _opt_in(world, mode)
    _run(cli, world)
    cloud = _text(_cloud(sent))
    assert ("quoted line" in cloud) is (mode == "cloud" and sent_in_cloud_mode)


def test_an_excluded_note_keeps_its_citers_local(cli, world, sent) -> None:
    (world.personal / "secretive.md").write_text("---\ndocket: false\n---\nx\n")
    (world.context / "diary.md").write_text("")
    (world.context / "chat-C0001-x.md").write_text(
        '---\ncategories: "[[Chats]]"\ntype: "[[diary]]"\ndocket_id: C0001\n'
        f"created: {days_ago(1)}\norigin: personal:secretive.md\n---\n\n"
        "## Decisions\n\n- quoted line\n"
    )
    world.areas.write_text(
        "- {name: Diary, kind: work, hub: personal, anchor: diary, notes: ['plain*']}\n"
    )
    _opt_in(world)
    _run(cli, world)
    assert "quoted line" not in _text(_cloud(sent))


@pytest.mark.parametrize(
    "text",
    [
        "sk-or-v1-" + "FAKE" * 3,
        "ghp_" + "FAKE" * 4,
        "github_pat_" + "FAKE" * 4,
        "AKIA" + "FAKE" * 4,
        "xoxb-" + "000000-FAKE",
        "-----BEGIN " + "FAKE KEY-----",
        "password=" + "x" * 16,
        "API_KEY = " + "x" * 16,
        "token=" + "x" * 16,
        "FAKEq7Rk2mZx9LpT4vBn8WcY3hJd6FsA1gQe",  # random-looking
        "9f3a1c7e5b0d2f8a6c4e1b9d7a3f5c0e8b2d4a6f",  # 40 hex characters
    ],
)
def test_scan_catches(text) -> None:
    assert secretscan.find(f"before {text} after")


@pytest.mark.parametrize(
    "text",
    [
        "a risk-adjusted task-oriented plan",
        "password=short",
        "src/pkg/commands/report.py and experiments/exp01_static_baseline_table",
        "idea-demo-0018-flat-grid-2d-smooth-falloff-by-cell-distance",
        "feature/SmoothFalloffByCellDistanceOnTheFlatGrid",
        "x" * 60,
    ],
)
def test_scan_passes_ordinary_text(text) -> None:
    assert secretscan.find(text) is None


@pytest.mark.parametrize(
    "table",
    [
        '[privacy]\npersonal = "Cloud"',
        '[privacy]\nlocal_only = "Private/**"',
        "[models]\ncloud = 1",
    ],
)
def test_bad_config_is_refused(vault, table) -> None:
    vault.config.write_text(f"{vault.config.read_text()}\n{table}\n")
    with pytest.raises(DocketError):
        load_config()
