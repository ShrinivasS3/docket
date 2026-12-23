"""handoff, question and inbox, on synthetic notes."""

import json
import threading

import pytest

from docket import frontmatter as fm
from docket.commands.handoff import run_handoff_take
from docket.config import Refused, load_config
from tests.conftest import snapshot


def _new(vault, cli, to="cc", title="Port it", *extra):
    body = vault.root / "body.md"
    body.write_text("Do the thing.\n")
    return cli(
        "handoff", "new", "--to", to, "--from", "web", "--project", "TestProj",
        "--title", title, "--file", str(body), "--harness", "web", "--model", "m1",
        *extra,
    )  # fmt: skip


def _fields(vault, pattern="handoff-H0001-*"):
    path = next(vault.context.glob(pattern))
    return fm.load(path.read_text())[0]


def _inbox(cli, to="cc", *extra):
    code, out, _ = cli("inbox", "--to", to, "--json", *extra)
    assert code == 0
    return [item["id"] for item in json.loads(out)["items"]]


def test_walk_open_taken_done(vault, cli):
    assert _new(vault, cli)[0] == 0
    assert _fields(vault)["status"] == "[[Open]]" and _inbox(cli) == ["H0001"]
    assert cli("handoff", "take", "H0001", "--by", "cc/m2")[0] == 0
    fields = _fields(vault)
    assert (fields["status"], fields["taken_by"]) == ("[[Taken]]", "cc/m2")
    assert _inbox(cli) == []
    assert cli("handoff", "done", "H0001", "--result", "abc1234")[0] == 0
    fields = _fields(vault)
    assert (fields["status"], fields["result"]) == ("[[Done]]", "abc1234")
    for anchor in ("Handoffs", "Open", "Taken", "Done"):
        assert (vault.context / f"{anchor}.md").read_text() == ""
    assert cli("check")[0] == 0


def test_second_take_exits_1_and_changes_nothing(vault, cli):
    _new(vault, cli)
    cli("handoff", "take", "H0001", "--by", "cc/first")
    before = snapshot(vault.context)
    code, _, err = cli("handoff", "take", "H0001", "--by", "cc/second")
    assert code == 1 and "not Open" in err
    assert snapshot(vault.context) == before


def test_done_from_open_or_without_result_is_refused(vault, cli):
    _new(vault, cli)
    before = snapshot(vault.context)
    assert cli("handoff", "done", "H0001", "--result", "x")[0] == 1
    cli("handoff", "take", "H0001", "--by", "cc/m")
    taken = snapshot(vault.context)
    with pytest.raises(SystemExit):
        cli("handoff", "done", "H0001")
    assert cli("handoff", "done", "H0001", "--result", " ")[0] == 2
    assert snapshot(vault.context) == taken != before


def test_concurrent_takes_let_exactly_one_win(vault, cli):
    _new(vault, cli)
    cfg = load_config(str(vault.config))
    won, lost = [], []
    start = threading.Barrier(8)

    def claim(n):
        start.wait()
        try:
            run_handoff_take(cfg, "H0001", by=f"cc/{n}")
            won.append(n)
        except Refused:
            lost.append(n)

    threads = [threading.Thread(target=claim, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(won) == 1 and len(lost) == 7
    assert _fields(vault)["taken_by"] == f"cc/{won[0]}"


def test_inbox_lists_exactly_the_open_handoffs_addressed_there(vault, cli):
    _new(vault, cli, "cc", "one")
    _new(vault, cli, "local", "two")
    _new(vault, cli, "cc", "three")
    _new(vault, cli, "web", "four")
    for audience in ("claude", "me"):
        cli("question", "new", "--project", "TestProj", "--for", audience,
            "--text", f"why {audience}?")  # fmt: skip
    before = snapshot(vault.context)
    assert _inbox(cli) == ["H0001", "H0003"]
    assert _inbox(cli, "local") == ["H0002", "Q0002"]
    assert _inbox(cli, "web") == ["H0004", "Q0001"]
    assert _inbox(cli, "cc", "--project", "OtherProj") == []
    assert snapshot(vault.context) == before


def test_question_closes_once(vault, cli):
    cli("question", "new", "--project", "TestProj", "--for", "claude", "--text", "q?")
    assert cli("question", "done", "Q0001", "--answer", "C0001")[0] == 0
    fields = _fields(vault, "question-Q0001-*")
    assert (fields["status"], fields["answer"]) == ("[[Done]]", "C0001")
    assert cli("question", "done", "Q0001", "--answer", "other")[0] == 1
    assert _inbox(cli, "web") == []


def test_origin_pins_a_record_and_keeps_other_refs(vault, cli):
    _new(vault, cli, "cc", "one", "--origin", "abc1234")
    assert _fields(vault)["origin"] == "abc1234"
    _new(vault, cli, "cc", "two", "--origin", "H0001")
    origin = _fields(vault, "handoff-H0002-*")["origin"]
    assert origin.startswith("context:handoff-H0001-one.md@blob:")
    assert "unchanged" in _new(vault, cli, "cc", "two")[1]
