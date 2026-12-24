"""One-line summaries for hot and warm areas, cached by a hash of their inputs.

The privacy split is decided here and nowhere else. An area of the personal hub,
or of kind `hobby`, goes to the local Ollama server only. Every other area goes
to OpenRouter, and its prompt is built from context records and git logs, plus
personal notes that say `share: cloud` themselves. A backend that is not
configured or does not answer is skipped: the page is written either way.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import unicodedata
import urllib.error
import urllib.request
from collections.abc import Callable
from contextlib import closing
from functools import cached_property
from pathlib import Path

from docket import frontmatter as fm
from docket import hq
from docket.config import Config
from docket.notes import Record, iter_markdown, load_records

CACHE_FILE = "hq-cache.sqlite"
# Fixed, not $OLLAMA_HOST: a personal prompt must not be sent anywhere else.
LOCAL_URL = "http://localhost:11434/api/chat"
CLOUD_URL = "https://openrouter.ai/api/v1/chat/completions"
KEY_ENV = "OPENROUTER_API_KEY"
DEFAULT_LOCAL_MODEL = "gemma4:12b-mlx"
LOCAL_TIMEOUT = 180  # the first call loads the model
CLOUD_TIMEOUT = 60
MAX_COMMITS = 10
MAX_NOTES = 3
NOTE_CHARS = 600
LINE_CHARS = 200
ASK = (
    "Say in one plain sentence of at most 25 words where this work stands. "
    "Use only the facts below. Reply with the sentence only.\n\n"
)


CITING = ("origin", "source", "sources")
LINEAGE = ("supersedes", "parent")
CHAIN_STEPS = 3
_LINK = re.compile(r"\[\[([^\[\]\n]+)\]\]")
_SUFFIX = re.compile(r"@(blob:)?[0-9a-fA-F]{7,}$")  # a pinned commit or blob


class Unavailable(Exception):
    """A backend that should not be tried again this run."""


def _post(url: str, payload: dict, headers: dict, timeout: float, opener) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers},
    )
    with opener.open(request, timeout=timeout) as response:
        return json.load(response)


def call_local(model: str, prompt: str) -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "think": False,
    }
    try:
        got = _post(LOCAL_URL, payload, {}, LOCAL_TIMEOUT, opener)
        return str(got["message"]["content"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Unavailable(f"Ollama did not answer with {model} ({exc})") from exc


def call_cloud(model: str, prompt: str, key: str) -> str:
    payload = {"model": model, "messages": [{"role": "user", "content": prompt}]}
    headers = {"Authorization": f"Bearer {key}"}
    try:
        got = _post(
            CLOUD_URL,
            payload,
            headers,
            CLOUD_TIMEOUT,
            urllib.request.build_opener(),
        )
        return str(got["choices"][0]["message"]["content"])
    except urllib.error.HTTPError as exc:
        # 402 and 403 are credit and key limits: more calls only stall (X0068)
        raise Unavailable(f"OpenRouter answered HTTP {exc.code}") from exc
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        raise Unavailable(f"OpenRouter did not answer ({type(exc).__name__})") from exc


def is_local(area: hq.Area) -> bool:
    return area.hub == "personal" or area.kind == "hobby"


def _shared(path: Path) -> bool:
    try:
        fields, _ = fm.load(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, fm.MalformedFrontmatter):
        return False
    return str((fields or {}).get("share", "")).strip().lower() == "cloud"


def _folded(path: Path) -> Path:
    # the macOS filesystem ignores case and Unicode form, so the check must too
    return Path(unicodedata.normalize("NFC", str(path)).casefold())


def _cited_note(value: str, cfg: Config) -> Path | None:
    """The personal-vault file a citation points at, or None when it points
    elsewhere. It need not exist."""
    text = _SUFFIX.sub("", value.strip())
    vault = cfg.personal.expanduser().resolve()
    if text.lower().startswith("personal:"):
        return vault / text[len("personal:") :].strip()
    if not text or text.startswith("[[") or text.lower().startswith("context:"):
        return None
    path = Path(text).expanduser()
    if not path.is_absolute():
        if path.parts[0].casefold() == vault.name.casefold():
            path = vault.parent / path
        elif (vault / path).is_file() and not (cfg.context / path).is_file():
            path = vault / path
        else:
            return None
    path = path.resolve()
    return path if _folded(path).is_relative_to(_folded(vault)) else None


def _name(text: str) -> str:
    """A note name as a lookup key: no extension, case or Unicode form."""
    return unicodedata.normalize("NFC", text).strip().casefold().removesuffix(".md")


def _names(root: Path) -> dict[str, list[Path]]:
    """Every markdown file of a vault under its file name and its path, the two
    ways a wikilink can name it."""
    found: dict[str, list[Path]] = {}
    for path in iter_markdown(root) if root.is_dir() else []:
        relative = path.relative_to(root).as_posix()
        for key in {_name(path.name), _name(relative)}:
            found.setdefault(key, []).append(path)
    return found


class Citations:
    """Which context records may not be sent to a cloud model.

    A record cites a personal note by a path in `origin`, `source` or `sources`,
    or by a wikilink anywhere in it that names no context note. It is private if
    it, or a record it descends from within CHAIN_STEPS, cites one that does not
    say `share: cloud`.
    """

    def __init__(self, cfg: Config):
        self.cfg = cfg

    @cached_property
    def _context(self) -> dict[str, list[Path]]:
        return _names(self.cfg.context)

    @cached_property
    def _personal(self) -> dict[str, list[Path]]:
        return _names(self.cfg.personal)

    @cached_property
    def _records(self) -> tuple[dict[Path, Record], dict[str, Record]]:
        # excluded records too: the chain may run through one
        records, _ = load_records(self.cfg.context)
        return (
            {r.path: r for r in records},
            {r.docket_id.casefold(): r for r in records if r.docket_id},
        )

    def _cites(self, record: Record) -> bool:
        cited = [
            note
            for value in _values(record, CITING)
            if (note := _cited_note(value, self.cfg)) is not None
        ]
        for link in _LINK.findall(record.text):
            key = _name(fm.link_name(f"[[{link}]]"))
            if key not in self._context:
                cited += self._personal.get(key, [])
        return any(not _shared(note) for note in cited)

    def _parents(self, record: Record) -> tuple[list[Record], bool]:
        """(records it descends from, whether a `context:` ref leads nowhere)."""
        by_path, by_id = self._records
        found, lost = [], False
        for value in _values(record, (*CITING, *LINEAGE)):
            text = _SUFFIX.sub("", value.strip())
            pinned = text.lower().startswith("context:")
            if pinned:
                text = text[len("context:") :]
            text = fm.link_name(text)
            parent = by_id.get(text.casefold())
            paths = self._context.get(_name(text), [])
            found += [parent] if parent else []
            found += [by_path[path] for path in paths if path in by_path]
            lost = lost or (pinned and not parent and not paths)
        return found, lost

    def private(self, record: Record) -> bool:
        seen = {record.path}
        level = [record]
        for step in range(CHAIN_STEPS + 1):
            below: list[Record] = []
            for current in level:
                if self._cites(current):
                    return True
                if step == CHAIN_STEPS:
                    continue
                parents, lost = self._parents(current)
                if lost:
                    return True  # what cannot be read cannot be cleared
                for parent in parents:
                    if parent.path not in seen:
                        seen.add(parent.path)
                        below.append(parent)
            level = below
        return False


def _values(record: Record, keys: tuple[str, ...]) -> list[str]:
    found = []
    for key in keys:
        value = record.fields.get(key)
        items = value if isinstance(value, list) else [value]
        found += [item for item in items if isinstance(item, str) and item.strip()]
    return found


def _record_lines(records: list) -> list[str]:
    lines = []
    idea = hq.pick_idea(records, None)
    if idea:
        gate = fm.get_field(idea.fields, "gate") or "none"
        verdict = fm.get_field(idea.fields, "verdict") or "pending"
        lines.append(f"Active idea: {idea.title}. Gate: {gate}. Verdict: {verdict}.")
    chats = sorted((r for r in records if r.category == "Chats"), key=hq.age_key)
    if chats:
        for heading in ("Decisions", "Open questions"):
            lines += [f"{heading}: {t}" for t in hq.section(chats[-1], heading)]
    for category in ("Handoffs", "Questions"):
        lines += [
            f"Open {category[:-1].lower()}: {r.title}"
            for r in hq.open_items(records, category)
        ]
    return lines


def build_prompt(area: hq.Area, material: dict, citations: Citations) -> str | None:
    """The prompt for one area, or None when there is nothing to say. It holds no
    date of today, so an unchanged area hashes the same tomorrow."""
    local = is_local(area)
    vault = citations.cfg.personal.expanduser().resolve()
    lines = [
        f"Commit {c.date}: {c.subject}"
        for c in material["commits"]
        if local or not c.repo.resolve().is_relative_to(vault)
    ][:MAX_COMMITS]
    records = material["records"]
    if not local:
        records = [r for r in records if not citations.private(r)]
    lines += _record_lines(records)
    if local:
        lines += material["files"]  # plan step and ledger row, from repo files
    notes = sorted(
        (n for n in material["notes"] if local or _shared(n.path)),
        key=lambda n: (max(n.dates, default=dt.date.min), n.rel),
        reverse=True,
    )
    for note in notes[:MAX_NOTES]:
        text = " ".join(note.body.split())[:NOTE_CHARS]
        lines.append(f"Note {note.path.stem}: {text}")
    if not lines:
        return None
    return f"{ASK}Area: {area.name} ({area.kind})\n" + "\n".join(lines)


def _clean(reply: str) -> str:
    for line in reply.splitlines():
        line = line.strip().strip("\"'*")
        if line:
            short = len(line) <= LINE_CHARS
            return line if short else line[: LINE_CHARS - 1].rstrip() + "…"
    return ""


def _backend(cfg: Config, local: bool) -> tuple[str, Callable[[str], str] | str]:
    """(model, call) for one side, or (model, why it cannot be used)."""
    if local:
        model = cfg.hq.local_model or DEFAULT_LOCAL_MODEL
        if model.endswith("cloud"):
            return model, f"[hq] local_model {model} runs in the cloud; refused"
        return model, lambda prompt: call_local(model, prompt)
    model = cfg.hq.lab_model
    if not model:
        return model, "no [hq] lab_model"
    key = os.environ.get(KEY_ENV)
    if not key:
        return model, f"no {KEY_ENV}"
    return model, lambda prompt: call_cloud(model, prompt, key)


def _open_cache(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE IF NOT EXISTS summaries "
        "(area TEXT PRIMARY KEY, hash TEXT NOT NULL, summary TEXT NOT NULL)"
    )
    return db


def summarize(
    cfg: Config,
    areas: list[hq.Area],
    built: list[dict],
    sources: hq.Sources,
    *,
    generate: bool,
) -> str:
    """Fill `summary` on hot and warm areas from the cache, calling a model for
    changed ones when `generate`. Returns one line of counts, or ""."""
    path = cfg.path.parent / CACHE_FILE
    if not generate and not path.is_file():
        return ""
    by_name = {a.name: a for a in areas}
    citations = Citations(cfg)
    backends = {side: _backend(cfg, side) for side in (True, False)}
    down: dict[bool, str] = {}
    made = cached = 0
    with closing(_open_cache(path)) as db:
        for entry in built:
            if entry["status"] not in ("hot", "warm"):
                continue
            area = by_name[entry["name"]]
            prompt = build_prompt(area, sources.material[area.name], citations)
            if prompt is None:
                continue
            local = is_local(area)
            model, call = backends[local]
            digest = hashlib.sha256(f"{local}\0{model}\0{prompt}".encode()).hexdigest()
            row = db.execute(
                "SELECT summary FROM summaries WHERE area = ? AND hash = ?",
                (area.name, digest),
            ).fetchone()
            if row:
                entry["summary"] = row[0]
                cached += 1
                continue
            if not generate or local in down:
                continue
            if isinstance(call, str):
                down[local] = call
                continue
            try:
                line = _clean(call(prompt))
            except Unavailable as exc:
                down[local] = str(exc)
                continue
            if line:
                entry["summary"] = line
                made += 1
                with db:
                    db.execute(
                        "REPLACE INTO summaries VALUES (?, ?, ?)",
                        (area.name, digest, line),
                    )
    if not generate:
        return ""
    skipped = "".join(f"; skipped: {why}" for why in down.values())
    return f"summaries: {made} new, {cached} cached{skipped}"
