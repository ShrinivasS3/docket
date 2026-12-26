"""docket paper, and the hermes harness, on synthetic notes."""

import json

import pytest

from docket import frontmatter as fm
from docket.commands.paper import arxiv_id, doi
from tests.conftest import snapshot

ARXIV = "https://arxiv.org/abs/2401.01234"


def _add(cli, url=ARXIV, title="Cats at sea", *extra):
    return cli(
        "paper", "add", "--url", url, "--title", title, "--project", "TestProj", *extra
    )


def _papers(vault):
    return sorted(vault.context.glob("paper-*.md"))


def test_add_writes_one_record(vault, cli):
    code, out, err = _add(
        cli, ARXIV, "Cats at sea", "--why", "how cats swim", "--model", "m1"
    )
    assert code == 0, err
    [path] = _papers(vault)
    assert path.name == "paper-P0001-cats-at-sea.md"
    fields, body = fm.load(path.read_text())
    assert fields["categories"] == "[[Papers]]" and fields["status"] == "[[Unread]]"
    assert (fields["arxiv_id"], fields["url"]) == ("2401.01234", ARXIV)
    assert (fields["model"], fields["harness"]) == ("m1", "")
    assert body.strip() == f"how cats swim\n\n<{ARXIV}>"
    assert (vault.context / "Unread.md").read_text() == ""
    assert cli("check")[0] == 0


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (ARXIV, "https://arxiv.org/pdf/2401.01234v3.pdf"),
        (ARXIV, "https://doi.org/10.48550/arXiv.2401.01234"),
        ("https://doi.org/10.1234/Ab.5", "http://pub.example/doi/full/10.1234/ab.5"),
        (
            "https://doi.org/10.1101/2024.01.01.000001",
            "https://www.biorxiv.org/content/10.1101/2024.01.01.000001v2.full.pdf",
        ),
        ("https://example.org/p/1/", "http://www.example.org/p/1?utm_source=x#top"),
    ],
)
def test_duplicate_is_refused(vault, cli, first, second):
    assert _add(cli, first)[0] == 0
    before = snapshot(vault.context)
    code, _, err = _add(cli, second, "Another title", "--idea", "nope")
    assert code == 1 and "P0001 already has" in err
    assert snapshot(vault.context) == before


def test_different_papers_are_kept(vault, cli):
    for url in (ARXIV, "https://arxiv.org/abs/2401.01235", "https://x.org/a?id=1",
                "https://x.org/a?id=2"):  # fmt: skip
        assert _add(cli, url)[0] == 0
    assert len(_papers(vault)) == 4


def test_ids_from_urls():
    assert arxiv_id("https://arxiv.org/abs/hep-th/9901001v2") == "hep-th/9901001"
    assert arxiv_id("https://example.org/2401.01234") == ""
    assert doi("https://x.org/a?id=10.1234/q.7&type=printable") == "10.1234/q.7"


def test_bad_url_and_unknown_idea_write_nothing(vault, cli):
    before = snapshot(vault.context)
    assert _add(cli, "arxiv.org/abs/2401.01234")[0] == 2
    assert _add(cli, ARXIV, "t", "--idea", "nope")[0] == 2
    assert _add(cli, ARXIV, "t", "--dry-run")[0] == 0
    assert snapshot(vault.context) == before


def test_list_and_mark(vault, cli):
    _add(cli)
    _add(cli, "https://arxiv.org/abs/2401.00002", "Second")
    assert cli("paper", "mark", "P0001", "read")[0] == 0
    before = snapshot(vault.context)
    code, out, _ = cli("paper", "list", "--status", "unread", "--project", "testproj")
    assert code == 0 and "P0002" in out and "P0001" not in out
    assert "P0001  Read" in cli("paper", "list")[1]
    assert cli("paper", "list", "--project", "OtherProj")[1] == "papers: none\n"
    assert cli("paper", "list", "--status", "done")[0] == 2
    assert "already Read" in cli("paper", "mark", "P0001", "read")[1]
    assert snapshot(vault.context) == before
    assert cli("paper", "mark", "P0001", "skipped")[0] == 0


def test_state_shows_three_newest_unread(vault, cli, repo):
    for n in range(1, 6):
        _add(cli, f"https://arxiv.org/abs/2401.0000{n}", f"Paper {n}")
    cli("paper", "mark", "P0005", "read")
    code, out, err = cli("state", "TestProj", "--json")
    assert code == 0, err
    data = json.loads(out)
    assert [p["id"] for p in data["papers"]] == ["P0004", "P0003", "P0002"]
    assert data["papers_total"] == 4
    assert "Unread papers: (+1 more)" in cli("state", "TestProj")[1]


def test_a_paper_is_not_an_hq_event_and_status_is_not_a_project(vault, cli):
    _add(cli)
    areas = vault.root / "areas.yaml"
    areas.write_text("- {name: T, kind: research, hub: lab, anchor: TestProj}\n")
    code, out, err = cli("hq", "--areas", str(areas), "--json")
    assert code == 0, err
    assert json.loads(out)["areas"][0]["last_event"] is None
    cli("paper", "mark", "P0001", "read")
    assert cli("hq", "--draft-areas")[0] == 0
    draft = (vault.root / "hub" / "areas.draft.yaml").read_text()
    assert "Unread" not in draft and "name: Read" not in draft


def test_hermes_handoff(vault, cli):
    body = vault.root / "body.md"
    body.write_text("Watch these.\n")
    code, _, err = cli(
        "handoff", "new", "--to", "hermes", "--from", "hermes", "--project",
        "TestProj", "--title", "Watch", "--file", str(body), "--harness", "cc",
        "--model", "m1",
    )  # fmt: skip
    assert code == 0, err
    code, out, _ = cli("inbox", "--to", "hermes", "--json")
    assert [i["id"] for i in json.loads(out)["items"]] == ["H0001"]
    assert cli("handoff", "take", "H0001", "--by", "hermes/m1")[0] == 0
    assert json.loads(cli("inbox", "--to", "hermes", "--json")[1])["items"] == []
