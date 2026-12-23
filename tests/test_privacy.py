"""Exclusion (.docketignore, docket: false) and the --hub / --scope filters."""

import json
import sqlite3

import pytest

from docket import index
from docket.config import load_config
from docket.notes import ignored, opted_out
from tests.test_index import ollama  # noqa: F401  (fixture)


def _record(vault, name, category, project, extra=""):
    (vault.context / f"{name}.md").write_text(
        f'---\ncategories: "[[{category}]]"\ntype: "[[{project}]]"\n'
        f"docket_id: {name}\ntitle: cat {name}\n{extra}---\n\ncat\n"
    )


def _setup(vault):
    _record(vault, "mine", "Ideas", "TestProj")
    _record(vault, "theirs", "Ideas", "OtherProj")
    _record(vault, "their-gotcha", "Gotchas", "OtherProj")
    (vault.context / "loose.md").write_text("---\ntitle: cat\n---\ncat\n")
    (vault.personal / "Open.md").write_text("cat\n")


def _secrets(vault):
    """Three private notes, each holding a word nothing else holds."""
    (vault.personal / "Diary").mkdir()
    (vault.personal / "Diary" / "day.md").write_text("cat zebrafolder\n")
    (vault.personal / "Flagged.md").write_text(
        "---\ndocket: false\n---\ncat zebraflag\n"
    )
    _record(vault, "secret", "Ideas", "TestProj", extra="docket: False\n")
    (vault.personal / ".docketignore").write_text("# private\nDiary/\n")


PRIVATE = ("day.md", "Flagged.md", "secret.md")


def _paths(cli, *argv):
    code, out, err = cli("recall", "cat", "--json", "--all", *argv)
    assert code == 0, err
    data = json.loads(out)
    return sorted(hit["path"] for hit in data["context"] + data["personal"])


def _rows(vault):
    with sqlite3.connect(index.index_path(load_config(vault.config))) as db:
        return [
            path
            for table in ("files", "chunks")
            for (path,) in db.execute(f"SELECT path FROM {table}")
        ]


def test_excluded_notes_have_no_index_rows(vault, cli, ollama):  # noqa: F811
    _setup(vault)
    _secrets(vault)
    cli("index")
    assert not [p for p in _rows(vault) if p.endswith(PRIVATE)]
    assert not any("zebra" in text for text in ollama)


@pytest.mark.parametrize("mode", [[], ["--lexical"]])
def test_recall_hides_private_notes_in_every_path(vault, cli, ollama, mode):  # noqa: F811
    _setup(vault)
    _secrets(vault)
    assert not [p for p in _paths(cli, *mode) if p.endswith(PRIVATE)]  # no index
    cli("index")
    assert not [p for p in _paths(cli, *mode) if p.endswith(PRIVATE)]


def test_note_made_private_after_indexing_is_hidden_then_purged(
    vault,
    cli,
    ollama,  # noqa: F811
):
    _setup(vault)
    note = vault.personal / "Later.md"
    note.write_text("cat quokkasecret\n")
    cli("index")
    target = index.index_path(load_config(vault.config))
    assert b"quokkasecret" in target.read_bytes()
    (vault.personal / ".docketignore").write_text("Later.md\n")
    assert "Later.md" not in _paths(cli)  # before re-indexing
    cli("index")
    assert b"quokkasecret" not in target.read_bytes()
    assert not [p for p in _rows(vault) if p.endswith("Later.md")]


@pytest.mark.parametrize("mode", [[], ["--lexical"]])
def test_scope_and_hub_filters(vault, cli, ollama, mode):  # noqa: F811
    _setup(vault)
    cli("index")
    project = ["--project", "TestProj", *mode]
    assert _paths(cli, "--scope", "isolated", *project) == ["mine.md"]
    shared = _paths(cli, "--scope", "project", *project)
    assert {"mine.md", "their-gotcha.md", "Open.md"} <= set(shared)
    assert "theirs.md" not in shared and "loose.md" not in shared
    assert "Open.md" not in _paths(cli, "--hub", "context", *mode)
    personal = _paths(cli, "--hub", "personal", *mode)
    assert "Open.md" in personal and "mine.md" not in personal


def test_filter_argument_errors(vault, cli):
    _setup(vault)
    for argv, message in (
        (["--scope", "isolated"], "needs --project"),
        (["--project", "TestProj"], "needs --scope"),
        (["--scope", "project", "--project", "Nope"], "no project anchor"),
        (
            ["--scope", "isolated", "--project", "TestProj", "--hub", "personal"],
            "no personal notes",
        ),
        (["--full", "mine", "--hub", "context"], "do not apply"),
    ):
        code, _, err = cli("recall", "cat", *argv)
        assert code == 2 and message in err, argv


def test_ignore_patterns_and_opt_out_spellings(tmp_path):
    def hit(rel, pattern):
        return ignored(tmp_path / rel, tmp_path, (pattern,))

    assert hit("a/Diary/x.md", "Diary/") and not hit("Diary.md", "Diary/")
    assert hit("a/b/x.md", "x.md") and hit("x.md", "**/x.md")
    assert hit("a/b/x.md", "a/b/") and not hit("z/a/b/x.md", "a/b/")
    assert hit("x.md", "/x.md") and not hit("a/x.md", "/x.md")
    assert hit("a/pay-2026.md", "pay-*")
    assert opted_out("docket: 'false'\r\n") and opted_out("docket: FALSE # no")
    assert not opted_out("the `docket: false` flag") and not opted_out("docket: true")
