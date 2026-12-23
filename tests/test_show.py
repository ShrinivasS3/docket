"""docket idea show on synthetic records with known links."""

from pathlib import Path

from docket.commands import show
from tests.conftest import snapshot


def _record(vault, name, category, docket_id, *fields):
    text = "\n".join(
        [
            "---",
            f'categories: "[[{category}]]"',
            'type: "[[TestProj]]"',
            f"docket_id: {docket_id}",
            f"title: T {docket_id}",
            *fields,
            "---",
            "",
            "Body names G0001 and [[finding-G0001-rule]]: not a field.",
            "",
        ]
    )
    (vault.context / f"{name}.md").write_text(text)


def _vault(vault):
    _record(
        vault,
        "finding-G0001-rule",
        "Findings",
        "G0001",
        'source: ["[[idea-testproj-0001-a]]", "[[idea-testproj-0002-b]]"]',
    )
    _record(
        vault, "idea-testproj-0001-a", "Ideas", "testproj-0001", "inherits: [G0001]"
    )
    _record(
        vault,
        "idea-testproj-0002-b",
        "Ideas",
        "testproj-0002",
        "parent: testproj-0001",
    )
    _record(
        vault,
        "handoff-H0001-h",
        "Handoffs",
        "H0001",
        "origin: context:finding-G0001-rule.md@blob:abc123",
        "result: C0001",
    )
    _record(vault, "chat-C0001-c", "Chats", "C0001", "origin: somewhere else")
    _record(vault, "gotcha-X0001-g", "Gotchas", "X0001", "scope: [G00010, x-G0001]")


def _show(cli, docket_id):
    code, out, err = cli("idea", "show", docket_id)
    assert code == 0, err
    links, backlinks = out.split("## links\n")[1].split("## backlinks\n")
    return links.strip("\n").split("\n"), backlinks.strip("\n").split("\n")


def _line(docket_id, name):
    return f"  {docket_id} · T {docket_id} · {name}.md"


A = _line("testproj-0001", "idea-testproj-0001-a")
B = _line("testproj-0002", "idea-testproj-0002-b")
G = _line("G0001", "finding-G0001-rule")
H = _line("H0001", "handoff-H0001-h")


def test_show_links_both_ways(vault, cli):
    _vault(vault)
    links, backlinks = _show(cli, "g0001")
    assert links == ["source (2)", A, B]
    assert backlinks == ["ideas (1)", A, "handoffs (1)", H]

    links, backlinks = _show(cli, "testproj-0001")
    assert links == ["inherits (1)", G]
    assert backlinks == ["ideas (1)", B, "findings (1)", G]

    links, backlinks = _show(cli, "H0001")
    assert links == ["origin (1)", G]
    assert backlinks == ["none"]

    links, backlinks = _show(cli, "C0001")
    assert links == ["origin (1)", "  somewhere else (no record)"]
    assert backlinks == ["handoffs (1)", H]


def test_show_is_read_only(vault, cli):
    _vault(vault)
    before = snapshot(*vault.roots)
    _show(cli, "G0001")
    assert snapshot(*vault.roots) == before
    source = Path(show.__file__).read_text()
    for forbidden in ("fsio", "write_", "os.replace", "unlink", "mkdir", "open("):
        assert forbidden not in source, forbidden
    code, _, err = cli("idea", "show", "nope-1")
    assert code == 2 and "no context record" in err
