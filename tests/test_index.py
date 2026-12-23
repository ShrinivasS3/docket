"""docket index and semantic recall, with a fake embedder instead of Ollama."""

import json
import os

import pytest

from docket import index

WORDS = ("cat", "ocean", "rocket")


@pytest.fixture
def ollama(monkeypatch):
    """One axis per word in WORDS. Returns the list of texts sent to be embedded."""
    sent: list[str] = []

    def fake(model, texts, timeout):
        sent.extend(texts)
        return [index._unit([t.lower().count(w) + 0.01 for w in WORDS]) for t in texts]

    monkeypatch.setattr(index, "embed", fake)
    return sent


def _notes(vault):
    (vault.context / "idea-testproj-0001-cat.md").write_text(
        '---\ncategories: "[[Ideas]]"\ntype: "[[TestProj]]"\n'
        'status: "[[Parked]]"\ndocket_id: testproj-0001\ntitle: Cat study\n'
        "attended: false\n---\n\ncat cat cat BODYONLY\n"
    )
    (vault.personal / "Sea.md").write_text("Intro.\nThe ocean is wide.\n")
    (vault.personal / "Space.md").write_text("A rocket launch.\n")


def test_index_embeds_once_then_nothing(vault, cli, ollama):
    _notes(vault)
    code, out, _ = cli("index")
    assert code == 0 and "4 files changed" in out  # three notes and Dashboard
    first = len(ollama)
    assert first > 0
    assert all(t.startswith("title: none | text: ") for t in ollama)
    code, out, _ = cli("index")
    assert code == 0 and "0 chunks embedded" in out and len(ollama) == first
    os.utime(vault.personal / "Sea.md", (0, 0))  # touched, same bytes
    code, out, _ = cli("index")
    assert "0 files changed" in out and len(ollama) == first


def test_index_skips_what_the_corpus_rules_skip(vault, cli, ollama):
    for folder in ("Templates", "Attachments", ".hidden"):
        (vault.personal / folder).mkdir()
        (vault.personal / folder / "x.md").write_text("cat")
    (vault.personal / "Big.md").write_text("cat " * 100_000)
    (vault.personal / "Private.md").write_text("---\ndocket: false\n---\ncat\n")
    cli("index")
    assert not any("cat" in t for t in ollama)


def test_index_reembeds_on_model_change_and_drops_deleted(vault, cli, ollama):
    _notes(vault)
    cli("index")
    first = len(ollama)
    (vault.personal / "Space.md").unlink()
    code, out, _ = cli("index")
    assert "1 removed" in out and len(ollama) == first
    vault.config.write_text(
        vault.config.read_text() + '\n[recall]\nembed_model = "nomic-embed-text"\n'
    )
    cli("index")
    assert ollama[first:] and ollama[-1].startswith("search_document: ")


def test_semantic_recall_ranks_tags_and_hides_bodies(vault, cli, ollama):
    _notes(vault)
    cli("index")
    before = index.index_path(index_cfg(vault)).read_bytes()
    code, out, err = cli("recall", "cat", "--k", "2")
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert lines[0] == 'top 2 file(s) for "cat" (semantic)'
    assert lines[1].startswith("[context] 1.000 · testproj-0001 · Ideas")
    assert "UNATTENDED" in lines[1] and "marked UNATTENDED" in out
    assert "BODYONLY" not in out
    code, out, _ = cli("recall", "ocean", "--json")
    data = json.loads(out)
    assert data["mode"] == "semantic"
    assert data["hits"][0]["hub"] == "personal"
    assert data["hits"][0]["path"] == "Sea.md" and data["hits"][0]["line"] == 2
    code, out, _ = cli("recall", "ocean", "--unattended")
    assert "Sea.md" not in out and "testproj-0001" in out
    assert index.index_path(index_cfg(vault)).read_bytes() == before


def index_cfg(vault):
    from docket.config import load_config

    return load_config(vault.config)


def test_semantic_recall_warns_when_stale(vault, cli, ollama):
    _notes(vault)
    cli("index")
    (vault.personal / "New.md").write_text("cat\n")
    code, out, err = cli("recall", "cat")
    assert code == 0 and "1 notes changed" in err and "New.md" not in out


def test_recall_falls_back_without_index_or_ollama(vault, cli, ollama, monkeypatch):
    _notes(vault)
    code, out, err = cli("recall", "ocean")
    assert code == 0 and "no semantic index" in err and "[personal] Sea.md:2" in out
    cli("index")

    def down(*_args):
        raise index.IndexUnavailable("Ollama could not embed")

    monkeypatch.setattr(index, "embed", down)
    code, out, err = cli("recall", "ocean", "--json")
    assert code == 0 and "falling back" in err
    assert json.loads(out)["mode"] == "lexical"
    code, _, err = cli("index")
    assert code == 0  # nothing changed, so nothing to embed
    (vault.personal / "New.md").write_text("cat\n")
    code, _, err = cli("index")
    assert code == 2 and "index incomplete" in err
