"""Look for credentials in text about to leave this machine. It names the rule
that fired and never returns the matched text."""

from __future__ import annotations

import math
import re
from collections import Counter

_NOT_MID_WORD = r"(?<![A-Za-z0-9])"
_RULES = (
    ("sk- key", re.compile(_NOT_MID_WORD + r"sk-[A-Za-z0-9_-]{6,}")),
    ("GitHub token", re.compile(_NOT_MID_WORD + r"(ghp_|github_pat_)[A-Za-z0-9_]{6,}")),
    ("AWS key id", re.compile(_NOT_MID_WORD + r"AKIA[0-9A-Z]{8,}")),
    ("Slack token", re.compile(_NOT_MID_WORD + r"xox[abeoprs]-[A-Za-z0-9-]{6,}")),
    ("PEM block", re.compile(r"-----BEGIN")),
    ("assigned secret", re.compile(r"(?i)(password|token|api_key)\s*=\s*\S{16,}")),
)
_RUN = re.compile(r"[A-Za-z0-9+/_=-]{32,}")
# hex switches class too rarely for the test above, so it has its own
_HEX = re.compile(_NOT_MID_WORD + r"[0-9a-fA-F]{32,}(?![A-Za-z0-9])")
_SEPARATORS = re.compile(r"[+/_=-]")
MIN_ENTROPY = 3.5  # bits per character
MIN_HEX_ENTROPY = 3.0
MIN_SWITCHES = 0.3  # share of neighbours that change between lower, upper, digit


def _kind(char: str) -> str:
    return "d" if char.isdigit() else "u" if char.isupper() else "l"


def _entropy(text: str) -> float:
    return -sum(
        n / len(text) * math.log2(n / len(text)) for n in Counter(text).values()
    )


def _mixed(text: str) -> bool:
    return any(c.isdigit() for c in text) and any(c.isalpha() for c in text)


def _random_looking(run: str) -> bool:
    """High entropy alone also describes long slugs and paths. Keys differ from
    them by switching between letters and digits, or cases, all the time."""
    text = _SEPARATORS.sub("", run)
    if not _mixed(text):
        return False
    switches = sum(_kind(a) != _kind(b) for a, b in zip(text, text[1:], strict=False))
    return _entropy(text) >= MIN_ENTROPY and switches / (len(text) - 1) >= MIN_SWITCHES


def find(text: str) -> str | None:
    """The name of the first rule `text` trips, or None."""
    for name, pattern in _RULES:
        if pattern.search(text):
            return name
    hex_key = any(
        _mixed(m.group()) and _entropy(m.group().lower()) >= MIN_HEX_ENTROPY
        for m in _HEX.finditer(text)
    )
    if hex_key or any(_random_looking(m.group()) for m in _RUN.finditer(text)):
        return "high-entropy run"
    return None
