"""The semantic index: note chunks and their embeddings in one SQLite file.

The index sits beside the config file (`~/.docket/index.sqlite` by default) and
holds note text from both hubs, so it is created owner-only. It is a cache:
deleting it costs one re-embed and nothing else. `build_index` is the only
writer; everything recall calls opens the database read-only.

Corpus, chunking and prefixes mirror docket-bench/bench_embed.py, so the
numbers measured there describe what is indexed here.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import urllib.request
from array import array
from collections.abc import Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass, replace
from operator import mul
from pathlib import Path

from docket.config import Config, DocketError
from docket.notes import ignore_patterns, ignored, opted_out

HUBS = ("context", "personal")
OLLAMA_URL = "http://localhost:11434/api/embed"
RRF_K = 60
BATCH = 16  # X0022/X0023: 16 GB machine
CHUNK_WORDS = 300
OVERLAP = 50
MAX_BYTES = 300 * 1024  # pasted reports and transcripts swamp the chunk count
EXCLUDE_DIRS = frozenset({"Templates", "Attachments"})
QUERY_TIMEOUT = 60
INDEX_TIMEOUT = 600

# (query prefix, document prefix) each model family was trained with.
PREFIXES = {
    "embeddinggemma": ("task: search result | query: ", "title: none | text: "),
    "qwen3-embedding": (
        "Instruct: Given a question about my research notes, "
        "retrieve the notes that answer it\nQuery: ",
        "",
    ),
    "nomic-embed-text": ("search_query: ", "search_document: "),
}

_TITLE = re.compile(r"^title:\s*(.+)$", re.M)
_WORD = re.compile(r"[a-z0-9]+")

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY, hub TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL, sha1 TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY, path TEXT NOT NULL, hub TEXT NOT NULL,
    chunk_no INTEGER NOT NULL, text TEXT NOT NULL, sha1 TEXT NOT NULL,
    vector BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS chunks_path ON chunks (path);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5 (text);
"""


class IndexUnavailable(Exception):
    """The index, or the vectors in it, cannot answer."""


@dataclass(frozen=True)
class Note:
    path: Path
    hub: str
    mtime_ns: int


@dataclass(frozen=True)
class FileHit:
    path: Path
    hub: str
    score: float
    chunk: str  # text of the file's best-scoring chunk


@dataclass(frozen=True)
class Result:
    hits: list[FileHit]
    stale: int  # notes changed since the index was built
    mode: str  # "semantic", "hybrid" or "bm25"
    fallback: str | None = None  # why the vectors were not used


def index_path(cfg: Config) -> Path:
    return cfg.path.parent / "index.sqlite"


def prefixes_for(model: str) -> tuple[str, str]:
    for family, pair in PREFIXES.items():
        if model.startswith(family):
            return pair
    return ("", "")


def corpus(cfg: Config) -> Iterator[Note]:
    """Every indexable note in both hubs. Empty files are vault anchors; notes
    covered by .docketignore or marked `docket: false` are never yielded."""
    if not cfg.context.is_dir():
        raise DocketError(f"context vault not found: {cfg.context}")
    for hub in HUBS:
        root = cfg.roots.get(hub)
        if root is None or not root.is_dir():
            continue
        patterns = ignore_patterns(root)
        for folder, dirs, files in os.walk(root):
            dirs[:] = sorted(
                d for d in dirs if d not in EXCLUDE_DIRS and not d.startswith(".")
            )
            for name in sorted(files):
                if not name.endswith(".md") or name.startswith("."):
                    continue
                if name == "README.md":
                    continue
                path = Path(folder) / name
                if ignored(path, root, patterns):
                    continue
                try:
                    info = path.stat()
                    if not 0 < info.st_size <= MAX_BYTES:
                        continue
                    if opted_out(_read(path)[0]):
                        continue
                except OSError:  # dangling symlink
                    continue
                yield Note(path, hub, info.st_mtime_ns)


def _read(path: Path) -> tuple[str, str]:
    """(text, sha1 of the bytes)."""
    data = path.read_bytes()
    return data.decode("utf-8", errors="ignore"), hashlib.sha1(data).hexdigest()


def chunk_note(path: Path, raw: str) -> list[str]:
    """The note's chunks: title, file name and body in overlapping word windows."""
    raw = raw.replace("\r\n", "\n")
    title, body = "", raw
    if raw.startswith("---") and (end := raw.find("\n---", 3)) != -1:
        found = _TITLE.search(raw[3:end])
        title = found.group(1).strip().strip('"') if found else ""
        body = raw[end + 4 :]
    words = f"{title}\n{path.stem.replace('-', ' ')}\n{body}".split()
    chunks = []
    for start in range(0, len(words), CHUNK_WORDS - OVERLAP):
        chunks.append(" ".join(words[start : start + CHUNK_WORDS]))
        if start + CHUNK_WORDS >= len(words):
            break
    return chunks


def _unit(vector: list[float]) -> array:
    norm = math.sqrt(sum(map(mul, vector, vector))) or 1.0
    return array("f", (x / norm for x in vector))


def embed(model: str, texts: list[str], timeout: float) -> list[array]:
    """Unit vectors from the local Ollama server, BATCH texts per request."""
    # No proxies: the payload is note text and must not leave the machine.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    vectors: list[array] = []
    for start in range(0, len(texts), BATCH):
        batch = texts[start : start + BATCH]
        request = urllib.request.Request(
            OLLAMA_URL,
            data=json.dumps({"model": model, "input": batch}).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with opener.open(request, timeout=timeout) as response:
                got = json.load(response)["embeddings"]
        except (OSError, ValueError, KeyError) as exc:
            raise IndexUnavailable(
                f"Ollama could not embed with {model} ({exc})"
            ) from exc
        if len(got) != len(batch):
            raise IndexUnavailable(f"Ollama returned {len(got)}/{len(batch)} vectors")
        vectors.extend(_unit(v) for v in got)
    return vectors


# ---------- writing ----------


def _drop(db: sqlite3.Connection, path: str) -> None:
    db.execute(
        "DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE path = ?)",
        (path,),
    )
    db.execute("DELETE FROM chunks WHERE path = ?", (path,))
    db.execute("DELETE FROM files WHERE path = ?", (path,))


def build_index(cfg: Config) -> str:
    """Bring the index up to date. A file is re-read when its mtime moved,
    re-chunked when its bytes changed, and only unseen chunk text is embedded."""
    model = cfg.recall.embed_model
    notes = list(corpus(cfg))
    target = index_path(cfg)
    target.parent.mkdir(parents=True, exist_ok=True)
    os.close(os.open(target, os.O_WRONLY | os.O_CREAT, 0o600))
    embedded = reused = changed = 0
    doc_prefix = prefixes_for(model)[1]

    with closing(sqlite3.connect(target)) as db:
        # A note that becomes private must not linger in freed pages.
        db.execute("PRAGMA secure_delete = ON")
        db.executescript(SCHEMA)
        stored = db.execute("SELECT value FROM meta WHERE key = 'model'").fetchone()
        if stored is None or stored[0] != model:
            with db:
                for table in ("files", "chunks", "chunks_fts"):
                    db.execute(f"DELETE FROM {table}")
                db.execute("INSERT OR REPLACE INTO meta VALUES ('model', ?)", (model,))
        known = {
            path: (mtime, sha1)
            for path, mtime, sha1 in db.execute(
                "SELECT path, mtime_ns, sha1 FROM files"
            )
        }
        gone = set(known) - {str(n.path) for n in notes}
        with db:
            for path in gone:
                _drop(db, path)

        pending: list[tuple[Note, str, list[str]]] = []

        def flush() -> None:
            """Embed the pending files and commit them together, so an
            interrupted run keeps what it finished."""
            nonlocal embedded, reused
            have: dict[str, bytes] = {}
            for note, _, _ in pending:
                have.update(
                    db.execute(
                        "SELECT sha1, vector FROM chunks WHERE path = ?",
                        (str(note.path),),
                    )
                )
            new = {
                _sha(text): text
                for _, _, chunks in pending
                for text in chunks
                if _sha(text) not in have
            }
            texts = [doc_prefix + t for t in new.values()]
            vectors = embed(model, texts, INDEX_TIMEOUT) if texts else []
            have.update((key, v.tobytes()) for key, v in zip(new, vectors, strict=True))
            embedded += len(new)
            with db:
                for note, file_sha, chunks in pending:
                    key = str(note.path)
                    _drop(db, key)
                    db.execute(
                        "INSERT INTO files VALUES (?, ?, ?, ?)",
                        (key, note.hub, note.mtime_ns, file_sha),
                    )
                    for number, text in enumerate(chunks):
                        sha1 = _sha(text)
                        reused += sha1 not in new
                        row = db.execute(
                            "INSERT INTO chunks "
                            "(path, hub, chunk_no, text, sha1, vector) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (key, note.hub, number, text, sha1, have[sha1]),
                        )
                        db.execute(
                            "INSERT INTO chunks_fts (rowid, text) VALUES (?, ?)",
                            (row.lastrowid, text),
                        )
            pending.clear()

        try:
            for note in notes:
                mtime, sha1 = known.get(str(note.path), (None, None))
                if mtime == note.mtime_ns:
                    continue
                raw, file_sha = _read(note.path)
                if file_sha == sha1:
                    with db:
                        db.execute(
                            "UPDATE files SET mtime_ns = ? WHERE path = ?",
                            (note.mtime_ns, str(note.path)),
                        )
                    continue
                changed += 1
                pending.append((note, file_sha, chunk_note(note.path, raw)))
                if sum(len(chunks) for _, _, chunks in pending) >= BATCH:
                    flush()
            flush()
        except IndexUnavailable as exc:
            raise DocketError(f"index incomplete: {exc}") from exc
        finally:
            if gone or changed:  # purge deleted text from the FTS segments
                with db:
                    db.execute(
                        "INSERT INTO chunks_fts (chunks_fts) VALUES ('optimize')"
                    )
                db.execute("VACUUM")
        files, total = db.execute(
            "SELECT (SELECT count(*) FROM files), (SELECT count(*) FROM chunks)"
        ).fetchone()

    return (
        f"index: {files} files, {total} chunks ({model})\n"
        f"  {changed} files changed, {len(gone)} removed, "
        f"{embedded} chunks embedded, {reused} reused\n  {target}"
    )


def _sha(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()


# ---------- reading (recall) ----------


def _connect_readonly(cfg: Config) -> sqlite3.Connection:
    target = index_path(cfg)
    if not target.is_file():
        raise IndexUnavailable("no semantic index; run `docket index`")
    return sqlite3.connect(f"{target.resolve().as_uri()}?mode=ro", uri=True)


def stale_count(cfg: Config, known: dict[str, tuple[int, str]]) -> int:
    """Notes added, edited or deleted since the index was built."""
    stale, seen = 0, set()
    for note in corpus(cfg):
        key = str(note.path)
        seen.add(key)
        mtime, sha1 = known.get(key, (None, None))
        if mtime != note.mtime_ns and (sha1 is None or _read(note.path)[1] != sha1):
            stale += 1
    return stale + len(set(known) - seen)


def bm25_hits(db: sqlite3.Connection, query: str) -> list[FileHit]:
    """Files holding any query word, ranked by their best chunk's FTS5 BM25."""
    words = _WORD.findall(query.lower())
    if not words:
        return []
    rows = db.execute(
        "SELECT c.path, c.hub, c.text, -bm25(chunks_fts) FROM chunks_fts "
        "JOIN chunks c ON c.id = chunks_fts.rowid WHERE chunks_fts MATCH ?",
        (" OR ".join(f'"{word}"' for word in words),),
    )
    return _best_per_file(
        (FileHit(Path(path), hub, score, text) for path, hub, text, score in rows)
    )


def _best_per_file(chunk_hits: Iterable[FileHit]) -> list[FileHit]:
    best: dict[Path, FileHit] = {}
    for hit in chunk_hits:
        if hit.path not in best or hit.score > best[hit.path].score:
            best[hit.path] = hit
    return sorted(best.values(), key=lambda h: (-h.score, str(h.path)))


def semantic_hits(model: str, query: str, rows: list[tuple]) -> list[FileHit]:
    """Every file in `rows`, ranked by its best chunk's exact cosine."""
    wanted = embed(model, [prefixes_for(model)[0] + query], QUERY_TIMEOUT)[0]

    def scored() -> Iterator[FileHit]:
        for path, hub, text, blob in rows:
            vector = array("f", blob)
            if len(vector) != len(wanted):
                raise IndexUnavailable("vector size changed; rebuild the index")
            yield FileHit(Path(path), hub, sum(map(mul, wanted, vector)), text)

    return _best_per_file(scored())


def fuse(
    semantic: list[FileHit], lexical: list[FileHit], weight: float
) -> list[FileHit]:
    """Weighted reciprocal rank fusion:
    weight * RRF(lexical) + (1 - weight) * RRF(semantic).
    A file keeps the semantic ranking's chunk."""
    score: dict[Path, float] = {}
    for share, ranking in ((1 - weight, semantic), (weight, lexical)):
        for rank, hit in enumerate(ranking, 1):
            score[hit.path] = score.get(hit.path, 0.0) + share / (RRF_K + rank)
    kept = {hit.path: hit for hit in (*lexical, *semantic)}
    fused = [replace(hit, score=score[path]) for path, hit in kept.items()]
    return sorted(fused, key=lambda h: (-h.score, str(h.path)))


def search(cfg: Config, query: str) -> Result:
    """Rank indexed files against the query: by embedding (mixed with BM25 when
    [recall] lexical_weight is above 0), or by BM25 alone when the model or its
    vectors cannot be used. Raises IndexUnavailable when there is no index."""
    model, weight = cfg.recall.embed_model, cfg.recall.lexical_weight
    try:
        with closing(_connect_readonly(cfg)) as db:
            stored = db.execute("SELECT value FROM meta WHERE key = 'model'").fetchone()
            known = {
                path: (mtime, sha1)
                for path, mtime, sha1 in db.execute(
                    "SELECT path, mtime_ns, sha1 FROM files"
                )
            }
            rows = db.execute(
                "SELECT path, hub, text, vector FROM chunks ORDER BY id"
            ).fetchall()
            if not rows:
                raise IndexUnavailable("semantic index is empty; run `docket index`")
            try:
                if stored is None or stored[0] != model:
                    raise IndexUnavailable(
                        f"index was not built with {model}; run `docket index`"
                    )
                hits = semantic_hits(model, query, rows)
            except IndexUnavailable as exc:
                mode, fallback, hits = "bm25", str(exc), bm25_hits(db, query)
            else:
                mode, fallback = "semantic", None
                if weight > 0:
                    mode, hits = "hybrid", fuse(hits, bm25_hits(db, query), weight)
    except sqlite3.Error as exc:
        raise IndexUnavailable(f"index unreadable ({exc}); run `docket index`") from exc
    return Result(hits, stale_count(cfg, known), mode, fallback)
