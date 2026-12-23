"""docket thread new and docket chat save, on synthetic notes."""

import datetime as dt

import pytest

from docket import frontmatter as fm
from docket import gitinfo
from tests.conftest import Git, snapshot
from tests.test_index import ollama  # noqa: F401  (fixture)

SECTIONS = ("Question", "Notes used", "Findings", "Decisions", "Open questions")


def _summary(vault, names=SECTIONS, findings="The rocket needs a second stage."):
    text = "".join(
        f"## {name}\n\n{findings if name == 'Findings' else 'About ' + name}\n\n"
        for name in names
    )
    path = vault.root / "summary.md"
    path.write_text(text)
    return str(path)


def _save(cli, path, *extra):
    return cli(
        "chat", "save", "--project", "TestProj", "--file", path,
        "--harness", "cc", "--model", "m1", *extra,
    )  # fmt: skip


def _thread(cli, title="Launch plan"):
    return cli("thread", "new", "--project", "TestProj", "--title", title)


def _fields(path):
    return fm.load(path.read_text())


def test_thread_new_writes_record_and_anchors(vault, cli):
    code, out, _ = _thread(cli)
    assert code == 0 and "thread-T0001-launch-plan.md" in out
    fields, body = _fields(vault.context / "thread-T0001-launch-plan.md")
    assert fields["categories"] == "[[Threads]]" and fields["type"] == "[[TestProj]]"
    assert fields["status"] == "[[Open]]" and fields["scope"] == "all"
    assert fields["harnesses"] == [] and fields["origin"] == ""
    assert body.strip() == "## Summary\n\n## Q1 — me"
    for anchor in ("Threads", "Open"):
        assert (vault.context / f"{anchor}.md").read_text() == ""
    assert cli("check")[0] == 0
    assert "unchanged" in _thread(cli)[1]


def test_new_project_anchor_is_created_and_case_is_reused(vault, cli):
    cli("thread", "new", "--project", "Fresh", "--title", "a")
    assert (vault.context / "Fresh.md").is_file()
    cli("thread", "new", "--project", "testproj", "--title", "b")
    fields, _ = _fields(vault.context / "thread-T0002-b.md")
    assert fields["type"] == "[[TestProj]]"
    assert cli("check")[0] == 0


@pytest.mark.parametrize("missing", SECTIONS)
def test_chat_save_refuses_a_missing_section(vault, cli, missing):
    path = _summary(vault, [n for n in SECTIONS if n != missing])
    before = snapshot(vault.context)
    code, _, err = _save(cli, path)
    assert code == 2 and f"missing: ## {missing}" in err
    assert snapshot(vault.context) == before


@pytest.mark.parametrize(
    "names", [SECTIONS[::-1], (*SECTIONS, "Extra"), (*SECTIONS, "Findings")]
)
def test_chat_save_refuses_wrong_shape(vault, cli, names):
    assert _save(cli, _summary(vault, names))[0] == 2
    assert not list(vault.context.glob("chat-*"))


def test_heading_inside_a_code_fence_is_text(vault, cli):
    path = _summary(vault, findings="```\n## not a section\n```")
    assert _save(cli, path)[0] == 0


def test_chat_on_thread_sets_origin_and_lists_id(vault, cli):
    git = Git(vault.context, vault.root)
    git("init", "-q")
    _thread(cli)
    thread = vault.context / "thread-T0001-launch-plan.md"
    thread.write_text(thread.read_text() + "\nhand-written line\n")

    assert _save(cli, _summary(vault), "--thread", "T0001")[0] == 0
    chat, body = _fields(vault.context / "chat-C0001-about-question.md")
    blob = gitinfo.run_git(vault.context, "hash-object", thread.name).strip()
    assert chat["origin"] == f"context:{thread.name}@blob:{blob}"
    git.commit("later", date=dt.date(2026, 9, 1))  # the autocommit, afterwards
    assert git("log", "--format=%s", f"--find-object={blob}").strip() == "later"
    assert (chat["harness"], chat["model"], chat["supersedes"]) == ("cc", "m1", "")
    assert "## Findings" in body
    fields, thread_body = _fields(thread)
    assert fields["chats"] == ["C0001"] and "hand-written line" in thread_body
    assert fields["harnesses"] == ["cc"]

    assert "unchanged" in _save(cli, _summary(vault), "--thread", "T0001")[1]
    _save(cli, _summary(vault, findings="Other."), "--thread", "T0001")
    fields = _fields(thread)[0]
    assert fields["chats"] == ["C0001", "C0002"] and fields["harnesses"] == ["cc"]
    assert cli("check")[0] == 0


def test_chat_save_unknown_thread_writes_nothing(vault, cli):
    before = snapshot(vault.context)
    code, _, err = _save(cli, _summary(vault), "--thread", "T0009")
    assert code == 2 and "T0009" in err
    assert snapshot(vault.context) == before


@pytest.mark.parametrize("path", ["-", "/dev/null"])
def test_chat_save_reads_regular_files_only(vault, cli, path):
    assert _save(cli, path)[0] == 2


def test_recall_finds_the_chat_after_index(vault, cli, ollama):  # noqa: F811
    _save(cli, _summary(vault))
    cli("index")
    code, out, _ = cli("recall", "rocket second stage", "--k", "3")
    assert code == 0 and "C0001" in out
