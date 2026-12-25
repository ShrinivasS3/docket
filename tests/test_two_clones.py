"""Two machines, two clones of one context vault, each writing without pulling.
Synthetic fixtures only."""

from __future__ import annotations

from .conftest import Git, days_ago


def _machine(vault, name: str, block: int):
    """A clone of the vault and a config that writes into it."""
    clone = vault.root / name
    Git(vault.root, vault.root)("clone", "-q", str(vault.context), str(clone))
    config = vault.root / f"{name}.toml"
    text = vault.config.read_text().replace(str(vault.context), str(clone))
    config.write_text(f'{text}\n[identity]\ndevice = "{name}"\nid_block = {block}\n')
    return Git(clone, vault.root), config


def _write(cli, config, tag: str, body) -> None:
    for argv in (
        ("gotcha", "--symptom", f"Trap {tag}", "--cause", "c", "--fix", "f",
         "--scope", "x", "--project", "TestProj"),
        ("capture", f"thought {tag}"),
        ("question", "new", "--project", "TestProj", "--for", "me",
         "--text", f"Why {tag}?"),
        ("handoff", "new", "--to", "cc", "--from", "web", "--project", "TestProj",
         "--title", f"Do {tag}", "--file", str(body), "--harness", "web",
         "--model", "m"),
    ):  # fmt: skip
        code, _, err = cli("--config", str(config), *argv)
        assert code == 0, err


def test_two_clones_never_share_an_id(vault, cli) -> None:
    hub = Git(vault.context, vault.root)
    hub("init", "-q")
    hub.commit("seed", days_ago(3))
    body = vault.root / "body.md"
    body.write_text("do it\n")
    (mac, mac_config), (lab, lab_config) = (
        _machine(vault, "mac", 0),
        _machine(vault, "cnslab", 1),
    )
    for git, config, tag in ((mac, mac_config, "one"), (lab, lab_config, "two")):
        _write(cli, config, tag, body)
        git("add", "-A")
        git("commit", "-q", "-m", tag)

    mac("pull", "-q", "--no-rebase", "--no-edit", str(lab.path), "HEAD")

    ids = sorted(
        line.split(": ", 1)[1]
        for path in mac.path.glob("*.md")
        for line in path.read_text().splitlines()
        if line.startswith("docket_id: ")
    )
    assert len(ids) == 8 and len(set(ids)) == 8, f"duplicate ids: {ids}"
    _, out, _ = cli("--config", str(mac_config), "check")
    assert "collides" not in out
    # the machine that now holds both still counts in its own block
    _write(cli, mac_config, "three", body)
    newest = [p.name for p in mac.path.glob("gotcha-X0002-*")]
    assert newest, "the mac did not continue its own numbering after the merge"
    print(f"ids after merge: {ids}")
