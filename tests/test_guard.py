"""docket guard and contrib/pre-push. Every private string here is made up."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from .conftest import Git, add_remote, days_ago, make_repo

SECRET = "zorblax"
HOOK = Path(__file__).parent.parent / "contrib" / "pre-push"


@pytest.fixture
def pushable(vault):
    git = make_repo(vault.projects, vault.root, "pub")
    bare = add_remote(git, vault.root)
    deny = vault.root / "denylist.txt"
    deny.write_text(f"# a comment\n{SECRET}\nproj-[0-9]{{4}}\n")
    return git, bare, deny


def _commit(git: Git, name: str, text: str, message: str = "change") -> None:
    (git.path / name).write_text(text)
    git("add", "-A")
    git("commit", "-q", "-m", message, date=days_ago(1))


def _guard(cli, git: Git, deny: Path, *argv: str) -> tuple[int, str]:
    code, out, err = cli(
        "guard", "--repo", str(git.path), "--denylist", str(deny), *argv
    )
    return code, out + err


def test_clean_addition_passes(cli, pushable) -> None:
    git, _, deny = pushable
    _commit(git, "a.txt", "nothing to see\n")
    assert _guard(cli, git, deny) == (0, "docket guard: 1 commit clean\n")


@pytest.mark.parametrize("text", [f"see {SECRET.upper()} notes", "id proj-0042"])
def test_block_names_file_and_line_without_the_match(cli, pushable, text) -> None:
    git, _, deny = pushable
    _commit(git, "a.txt", f"one\n{text}\n")
    code, out = _guard(cli, git, deny)
    assert code == 1
    assert "a.txt:2 in commit " in out
    assert SECRET not in out.lower() and "0042" not in out


def test_added_then_removed_is_still_blocked(cli, pushable) -> None:
    git, _, deny = pushable
    _commit(git, "a.txt", f"{SECRET}\n")
    _commit(git, "a.txt", "gone\n")
    assert _guard(cli, git, deny)[0] == 1


def test_published_lines_are_not_rescanned(cli, pushable) -> None:
    git, _, deny = pushable
    _commit(git, "a.txt", f"{SECRET}\n")
    git("push", "-q", "origin", "main")
    _commit(git, "a.txt", "removed it\n")
    assert _guard(cli, git, deny)[0] == 0


def test_message_and_file_name(cli, pushable) -> None:
    git, _, deny = pushable
    _commit(git, "a.txt", "fine\n", message=f"about {SECRET}")
    _commit(git, f"{SECRET}.md", f"{SECRET} again\n")
    code, out = _guard(cli, git, deny)
    assert code == 1
    assert "message, line 1" in out
    assert "a file name" in out
    assert "<file with a denylisted name>:1" in out
    assert SECRET not in out


def test_merge_scans_what_was_added_by_hand(cli, pushable) -> None:
    git, _, deny = pushable
    git("checkout", "-q", "-b", "side")
    _commit(git, "side.txt", "side\n")
    git("checkout", "-q", "main")
    _commit(git, "main.txt", "main\n")
    git("merge", "-q", "--no-commit", "side", date=days_ago(1))
    (git.path / "extra.txt").write_text(f"{SECRET}\n")
    git("add", "-A")
    git("commit", "-q", "-m", "merge", date=days_ago(1))
    code, out = _guard(cli, git, deny)
    assert code == 1
    assert "extra.txt:1" in out


def test_missing_denylist_fails_closed(cli, pushable) -> None:
    git, _, deny = pushable
    deny.unlink()
    code, out = _guard(cli, git, deny)
    assert code == 2
    assert "no denylist" in out


def test_pre_push_hook(vault, pushable) -> None:
    git, _, deny = pushable
    home = vault.root / "home"
    (home / ".docket").mkdir(parents=True)
    shutil.copy(deny, home / ".docket" / "denylist.txt")
    wrapper = vault.root / "docket-wrapper"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m docket "$@"\n')
    wrapper.chmod(0o755)
    hook = git.path / ".git" / "hooks" / "pre-push"
    shutil.copy(HOOK, hook)
    hook.chmod(0o755)
    env = {**git.env, "HOME": str(home), "DOCKET": str(wrapper)}

    def push() -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "-C", str(git.path), "push", "origin", "HEAD:refs/heads/work"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    _commit(git, "a.txt", "clean\n")
    assert push().returncode == 0
    _commit(git, "b.txt", f"{SECRET}\n")
    blocked = push()
    assert blocked.returncode != 0
    assert "b.txt:1" in blocked.stderr
    assert SECRET not in blocked.stdout + blocked.stderr
