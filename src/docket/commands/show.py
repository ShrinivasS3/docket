"""docket idea show: one record with its links, both ways.

Forward links are the ones the record's own fields hold. Backlinks are computed
on every run from every other record's fields, so nothing has to be kept in step.

This module has no write path: it imports no write helper.
tests/test_show.py asserts it. It never reads stdin.
"""

from __future__ import annotations

import re

from docket.config import Config, DocketError
from docket.notes import (
    EXCLUDED_LINE,
    Record,
    hidden,
    ignore_patterns,
    load_records,
)

FORWARD_KEYS = ("parent", "inherits", "source", "origin", "chats")
HEAD_KEYS = ("categories", "type", "status", "docket_id", "title")
KIND_ORDER = (
    "ideas",
    "findings",
    "gotchas",
    "threads",
    "chats",
    "handoffs",
    "questions",
)
WIDTH = 120


def _values(value: object) -> list[str]:
    """Every scalar inside a field, as text."""
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [text for item in value for text in _values(item)]
    return [] if value is None or value == "" else [str(value)]


def _target(ref: str) -> str:
    """The bare id or file name of a `[[link|alias]]` or `context:file@blob:x` ref."""
    ref = ref.strip()
    if ref.startswith("[[") and ref.endswith("]]"):
        ref = ref[2:-2].split("|")[0].split("#")[0]
    if ref.startswith("context:"):
        ref = ref.removeprefix("context:").split("@blob:")[0]
    return ref.rsplit("/", 1)[-1].removesuffix(".md").strip()


def _names(record: Record) -> re.Pattern[str]:
    """Matches a field that names this record: its id as a whole token, or its
    file as a wikilink or a file name."""
    stem = re.escape(record.path.stem)
    forms = [rf"\[\[(?:[^\]|#]*/)?{stem}(?:\.md)?[\]|#]", rf"(?<![\w-]){stem}\.md"]
    if record.docket_id:
        forms.append(rf"(?<![\w-]){re.escape(record.docket_id)}(?![\w-])")
    return re.compile("|".join(forms), re.IGNORECASE)


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= WIDTH else text[: WIDTH - 1].rstrip() + "…"


def _line(record: Record) -> str:
    # The file name is never clipped: it is what the reader opens next.
    title = _clip(record.title)
    return f"  {record.docket_id or '-'} · {title} · {record.path.name}"


def run_idea_show(cfg: Config, docket_id: str) -> str:
    records, _ = load_records(cfg.context)
    by_ref: dict[str, Record] = {}
    for record in records:
        for key in (record.docket_id, record.path.stem):
            if key:
                by_ref.setdefault(key.lower(), record)
    wanted = docket_id.strip().lower()
    subject = next((r for r in records if (r.docket_id or "").lower() == wanted), None)
    if subject is None:
        raise DocketError(f"no context record with docket_id {docket_id}")

    head = [subject.docket_id, subject.category, subject.project]
    head.append(f"status: {subject.status or '-'}")
    lines = [" · ".join(p for p in head if p), _clip(subject.title)]
    lines.append(subject.path.name)
    patterns = ignore_patterns(cfg.context)
    if hidden(subject.path, cfg.context, subject.text, patterns):
        lines.append(EXCLUDED_LINE)
    for key, value in subject.fields.items():
        if key not in HEAD_KEYS + FORWARD_KEYS and _values(value):
            lines.append(_clip(f"{key}: {', '.join(_values(value))}"))

    lines.append("## links")
    before = len(lines)
    for key in FORWARD_KEYS:
        refs = _values(subject.fields.get(key))
        if refs:
            lines.append(f"{key} ({len(refs)})")
        for ref in refs:
            found = by_ref.get(_target(ref).lower())
            lines.append(_line(found) if found else f"  {_clip(ref)} (no record)")
    if len(lines) == before:
        lines.append("none")

    names = _names(subject)
    groups: dict[str, list[Record]] = {}
    for record in records:
        if record.path == subject.path:
            continue
        if any(
            names.search(text)
            for key, value in record.fields.items()
            if key != "docket_id"
            for text in _values(value)
        ):
            groups.setdefault((record.category or "other").lower(), []).append(record)
    lines.append("## backlinks")
    order = [*KIND_ORDER, *sorted(set(groups) - set(KIND_ORDER))]
    for kind in order:
        if kind not in groups:
            continue
        lines.append(f"{kind} ({len(groups[kind])})")
        ranked = sorted(groups[kind], key=lambda r: r.path.name)
        lines.extend(_line(record) for record in ranked)
    if not groups:
        lines.append("none")
    return "\n".join(lines)
