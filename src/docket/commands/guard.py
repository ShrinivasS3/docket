"""docket guard: scan what a push would add for strings that must stay private.

The strings live in a local denylist that is never committed. A line of it is
matched as written and, when it compiles, as a regex; case is ignored. A finding
names the commit, file and line, never the matched text.

Every commit of the push is scanned, not the net diff: a string added in one
commit and removed in the next is still published. Added lines, commit messages
and file names count. No stdin: contrib/pre-push reads git's and passes the ids.
Anything that stops the scan blocks the push.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from docket.config import DocketError

DENYLIST = "~/.docket/denylist.txt"
_HUNK = re.compile(r"^@@ -\S+ \+(\d+)")


class Denylist:
    def __init__(self, path: Path):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            raise DocketError(
                f"no denylist at {path}: create it, one string or regex per line "
                "(it may be empty)"
            ) from None
        except (OSError, UnicodeDecodeError) as exc:
            raise DocketError(f"cannot read the denylist at {path}") from exc
        self.rules: list[tuple[int, str, re.Pattern | None]] = []
        for number, line in enumerate(text.splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                pattern = re.compile(line, re.IGNORECASE)
            except re.error:
                pattern = None  # a plain string such as "a (b"
            self.rules.append((number, line.casefold(), pattern))

    def match(self, text: str) -> int | None:
        """The denylist line number of the first rule `text` trips, or None."""
        folded = text.casefold()
        for number, literal, pattern in self.rules:
            if literal in folded or (pattern and pattern.search(text)):
                return number
        return None


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotepath=off", *args],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        # git's own message may quote a ref or a path, so it is not repeated
        raise DocketError(f"git {args[0]} failed in {repo}")
    return proc.stdout.decode("utf-8", errors="replace")


def _outgoing(repo: Path, tip: str, since: str | None, remote: str | None) -> list[str]:
    """Commits reachable from `tip` that the remote does not have."""
    args = [tip, "--not", f"--remotes={remote}" if remote else "--remotes"]
    if since and since.strip("0"):
        try:
            _git(repo, "cat-file", "-e", f"{since}^{{commit}}")
            args.append(since)
        except DocketError:
            pass  # not fetched here: scan more, not less
    return _git(repo, "rev-list", *args, "--").split()


def _added_lines(patch: str):
    """(path, line number, text) of every line a patch adds."""
    path, number, in_hunk = "", 0, False
    for line in patch.split("\n"):
        if line.startswith("diff --"):
            path, in_hunk = "", False
        elif hunk := _HUNK.match(line):
            number, in_hunk = int(hunk.group(1)), True
        elif not in_hunk:
            if line.startswith("+++ "):
                path = line[4:].rstrip("\t").strip('"').removeprefix("b/")
        elif line.startswith("+"):
            yield path, number, line[1:]
            number += 1


def _scan_commit(repo: Path, sha: str, deny: Denylist) -> list[str]:
    short = sha[:9]
    found = []
    message = _git(repo, "log", "-1", "--format=%B", sha, "--")
    for number, line in enumerate(message.split("\n"), 1):
        if rule := deny.match(line):
            found.append(
                f"commit {short} message, line {number} (denylist line {rule})"
            )
    # A merge is compared with what git would have merged by itself, so only
    # hand-made changes count; the merged commits are scanned on their own.
    show = ("show", "--format=", "--no-renames", "--diff-merges=remerge")
    names = _git(repo, *show, "--name-only", "-z", "--diff-filter=d", sha, "--")
    for name in names.split("\0"):
        if name and (rule := deny.match(name.lstrip("\n"))):
            found.append(f"commit {short}: a file name (denylist line {rule})")
    patch = _git(
        repo,
        *show,
        "-p",
        "-U0",
        "--text",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        sha,
        "--",
    )
    for path, number, text in _added_lines(patch):
        if rule := deny.match(text):
            # a path that matches would print the very string that is blocked
            shown = "<file with a denylisted name>" if deny.match(path) else path
            found.append(f"{shown}:{number} in commit {short} (denylist line {rule})")
    return found


def run_guard(
    repo: str,
    tip: str = "HEAD",
    *,
    since: str | None = None,
    remote: str | None = None,
    denylist: str | None = None,
) -> tuple[str, int]:
    deny = Denylist(Path(denylist or DENYLIST).expanduser())
    path = Path(repo)
    shas = _outgoing(path, tip, since, remote)
    found = [hit for sha in shas for hit in _scan_commit(path, sha, deny)]
    if found:
        head = "docket guard: blocked, denylisted text in what would be pushed:"
        return "\n".join([head, *(f"  {hit}" for hit in found)]), 1
    noun = "commit" if len(shas) == 1 else "commits"
    empty = "" if deny.rules else " (the denylist is empty)"
    return f"docket guard: {len(shas)} {noun} clean{empty}", 0
