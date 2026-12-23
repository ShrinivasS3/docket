"""docket index and semantic recall, with a fake embedder instead of Ollama."""

import json
import os
from pathlib import Path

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
    assert (
        lines[0] == 'top 1 context record(s), 2 personal note(s) for "cat" (semantic)'
    )
    assert lines[2].startswith("[context] 1.000 · testproj-0001 · Ideas")
    assert "UNATTENDED" in lines[2] and "marked UNATTENDED" in out
    assert "BODYONLY" not in out
    code, out, _ = cli("recall", "ocean", "--json")
    data = json.loads(out)
    assert data["mode"] == "semantic"
    assert data["personal"][0]["hub"] == "personal"
    assert data["personal"][0]["path"] == "Sea.md" and data["personal"][0]["line"] == 2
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


def test_recall_falls_back_to_stems_then_bm25(vault, cli, ollama, monkeypatch):
    _notes(vault)
    code, out, err = cli("recall", "ocean")
    assert code == 0 and "no semantic index" in err and "[personal] Sea.md:2" in out
    cli("index")

    def down(*_args):
        raise index.IndexUnavailable("Ollama could not embed")

    monkeypatch.setattr(index, "embed", down)
    code, out, err = cli("recall", "ocean", "--json")
    assert code == 0 and "falling back to BM25" in err
    data = json.loads(out)
    assert data["mode"] == "bm25"
    assert [h["path"] for h in data["personal"]] == ["Sea.md"]
    code, _, err = cli("index")
    assert code == 0  # nothing changed, so nothing to embed
    (vault.personal / "New.md").write_text("cat\n")
    code, _, err = cli("index")
    assert code == 2 and "index incomplete" in err


def test_model_mismatch_uses_bm25(vault, cli, ollama):
    _notes(vault)
    cli("index")
    vault.config.write_text(
        vault.config.read_text() + '\n[recall]\nembed_model = "other"\n'
    )
    code, out, err = cli("recall", "rocket")
    assert code == 0 and "not built with other" in err
    assert out.startswith(
        'top 0 context record(s), 1 personal note(s) for "rocket" (bm25)'
    )


def test_lexical_weight_mixes_bm25_ranks(vault, cli, ollama):
    _notes(vault)
    cli("index")
    vault.config.write_text(
        vault.config.read_text() + "\n[recall]\nlexical_weight = 0.5\n"
    )
    code, out, _ = cli("recall", "ocean", "--json")
    data = json.loads(out)
    assert data["mode"] == "hybrid" and data["personal"][0]["path"] == "Sea.md"


def test_fuse_weight_endpoints():
    def hits(*names):
        return [index.FileHit(Path(n), "context", 0.0, n) for n in names]

    semantic, lexical = hits("a", "b", "c"), hits("c", "b")
    assert [h.chunk for h in index.fuse(semantic, lexical, 0)] == ["a", "b", "c"]
    assert [h.chunk for h in index.fuse(semantic, lexical, 1)] == ["c", "b", "a"]


def _crowd(vault):
    """Four personal notes that all outrank the one middling context record."""
    (vault.context / "idea-testproj-0002-record.md").write_text(
        '---\ncategories: "[[Ideas]]"\ntype: "[[TestProj]]"\n'
        "docket_id: testproj-0002\ntitle: cat ocean\n---\n"
    )
    for i in range(4):
        (vault.personal / f"cat{i}.md").write_text(f"cat {i}\n")


def _lists(cli, *argv):
    code, out, err = cli("recall", "cat", "--json", *argv)
    assert code == 0, err
    data = json.loads(out)
    return len(data["context"]), len(data["personal"])


def test_recall_ranks_each_hub_on_its_own(vault, cli, ollama):
    _notes(vault)
    _crowd(vault)
    cli("index")
    assert _lists(cli) == (2, 3)
    assert _lists(cli, "--k", "1") == (1, 1)
    assert _lists(cli, "--k", "1", "--k-personal", "4") == (1, 4)
    assert _lists(cli, "--all") == (2, 7)  # 4 cats, Sea, Space, Dashboard
    code, out, _ = cli("recall", "cat", "--k", "1")
    assert out.index("## context records (1)") < out.index("## personal notes (1)")
    code, _, err = cli("recall", "cat", "--k-context", "0")
    assert code == 2 and "--k-context must be at least 1" in err


@pytest.mark.parametrize("mode", [(), ("--lexical",)])
def test_recall_hub_env_default(vault, cli, ollama, monkeypatch, mode):
    _notes(vault)
    (vault.personal / "Pet.md").write_text("A cat.\n")  # --lexical needs the word
    cli("index")

    def searched(*argv):
        return tuple(n > 0 for n in _lists(cli, *mode, *argv))

    monkeypatch.setenv("DOCKET_RECALL_HUB", "personal")
    assert searched() == (False, True)
    assert searched("--hub", "context") == (True, False)
    assert searched("--hub", "both") == (True, True)
    assert searched("--unattended") == (True, False)
    code, out, _ = cli("recall", "--full", "testproj-0001")
    assert code == 0 and "testproj-0001" in out
    monkeypatch.setenv("DOCKET_RECALL_HUB", "nope")
    code, _, err = cli("recall", "cat")
    assert code == 2 and "DOCKET_RECALL_HUB must be one of" in err
