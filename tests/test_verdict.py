"""docket idea verdict and docket thread close, on synthetic records."""

import pytest

from docket import frontmatter as fm
from tests.conftest import snapshot

IDEA = (
    '---\ncategories: "[[Ideas]]"\ntype: "[[TestProj]]"\n'
    'status: "[[In Progress]]"\ndocket_id: testproj-000{n}\ntitle: Idea {n}\n'
    "gate: it fails\ngate_date: 2026-08-01\nverdict: pending\n---\n\n# Idea {n}\n"
)


def _ideas(vault):
    paths = []
    for n in (1, 2):
        path = vault.context / f"idea-testproj-000{n}-x.md"
        path.write_text(IDEA.format(n=n))
        paths.append(path)
    return paths


def _fails(cli):
    return [ln for ln in cli("check")[1].splitlines() if ln.startswith("FAIL")]


def _verdict(cli, *argv):
    return cli("idea", "verdict", "testproj-0001", *argv)


def test_verdict_clears_one_overdue_gate(vault, cli):
    path, _ = _ideas(vault)
    assert len(_fails(cli)) == 2
    code, out, _ = _verdict(cli, "--verdict", "supported", "--note", "held up")
    assert code == 0 and "supports" in out
    fields, body = fm.load(path.read_text())
    assert fields["verdict"] == "supports"
    assert str(fields["verdict_date"]) == "2026-09-03"
    assert fields["status"] == "[[In Progress]]"
    assert "**Verdict note.** (2026-09-03, supports) held up" in body
    assert len(_fails(cli)) == 1


def test_verdict_status_and_notes_accumulate(vault, cli):
    path, _ = _ideas(vault)
    _verdict(cli, "--verdict", "inconclusive", "--note", "first")
    _verdict(cli, "--verdict", "refutes", "--status", "falsified", "--note", "second")
    fields, body = fm.load(path.read_text())
    assert fields["status"] == "[[Falsified]]"
    assert "first" in body and "second" in body
    assert (vault.context / "Falsified.md").is_file()


@pytest.mark.parametrize(
    "argv",
    [
        ("--verdict", "supports", "--unattended"),
        ("--verdict", "refuted on this protocol"),
        ("--verdict", "supports", "--status", "Nonsense"),
    ],
)
def test_verdict_refusals_write_nothing(vault, cli, argv):
    _ideas(vault)
    before = snapshot(*vault.roots)
    code, _, err = _verdict(cli, *argv)
    assert code != 0, err
    assert snapshot(*vault.roots) == before


def test_verdict_refused_on_an_unattended_machine(vault, cli):
    _ideas(vault)
    vault.config.write_text(
        vault.config.read_text() + '\n[identity]\ndevice = "mac"\nattended = false\n'
    )
    before = snapshot(*vault.roots)
    code, _, err = _verdict(cli, "--verdict", "supports")
    assert code != 0 and "only a person" in err
    assert snapshot(*vault.roots) == before


def test_thread_close_once(vault, cli):
    cli("thread", "new", "--project", "TestProj", "--title", "Plan")
    path = vault.context / "thread-T0001-plan.md"
    assert cli("thread", "close", "T0001")[0] == 0
    assert fm.load(path.read_text())[0]["status"] == "[[Done]]"
    before = path.read_bytes()
    code, _, err = cli("thread", "close", "T0001")
    assert code != 0 and "not Open" in err and path.read_bytes() == before
