"""`idea new --from-scratch` closes the capture it promotes."""

from __future__ import annotations


def test_promoted_capture_is_done_and_linked(vault, here, cli):
    assert cli("capture", "try a smaller sheet")[0] == 0
    assert cli("capture", "leave this one alone")[0] == 0
    here("checkout", "-q", "-b", "experiments/smaller-sheet")
    code, out, err = cli(
        "idea", "new", "--from-scratch", "smaller sheet", "--gate", "it fails"
    )
    assert code == 0, err
    assert "capture K0001 is Done" in out
    (done,) = vault.context.glob("capture-K0001-*.md")
    (idea,) = vault.context.glob("idea-testproj-0001-*.md")
    text = done.read_text()
    assert 'status: "[[Done]]"' in text
    assert f'promoted_to: "[[{idea.stem}]]"' in text
    (other,) = vault.context.glob("capture-K0002-*.md")
    assert 'status: "[[Open]]"' in other.read_text()
    assert cli("check")[1].count("missing anchor") == 0
