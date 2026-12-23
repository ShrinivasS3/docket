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
import sqlite3
import urllib.error
import urllib.request
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from docket import frontmatter as fm
from docket import hq
from docket.config import Config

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


def _shared(note: hq.Note) -> bool:
    try:
        fields, _ = fm.load(note.path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, fm.MalformedFrontmatter):
        return False
    return str((fields or {}).get("share", "")).strip().lower() == "cloud"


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


def build_prompt(area: hq.Area, material: dict, personal: Path) -> str | None:
    """The prompt for one area, or None when there is nothing to say. It holds no
    date of today, so an unchanged area hashes the same tomorrow."""
    local = is_local(area)
    vault = personal.expanduser().resolve()
    lines = [
        f"Commit {c.date}: {c.subject}"
        for c in material["commits"]
        if local or not c.repo.resolve().is_relative_to(vault)
    ][:MAX_COMMITS]
    lines += _record_lines(material["records"])
    if local:
        lines += material["files"]  # plan step and ledger row, from repo files
    notes = sorted(
        (n for n in material["notes"] if local or _shared(n)),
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
    backends = {side: _backend(cfg, side) for side in (True, False)}
    down: dict[bool, str] = {}
    made = cached = 0
    with closing(_open_cache(path)) as db:
        for entry in built:
            if entry["status"] not in ("hot", "warm"):
                continue
            area = by_name[entry["name"]]
            prompt = build_prompt(area, sources.material[area.name], cfg.personal)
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
