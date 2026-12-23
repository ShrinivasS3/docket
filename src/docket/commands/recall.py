"""docket recall: ranked search over the context vault and, read-only, the
personal vault.

The default is semantic: files are ranked by the exact cosine between the query
embedding and their best chunk in the index `docket index` builds (see
docket.index). Each hub is ranked on its own and prints as its own list: context
records (`--k-context`), then personal notes (`--k-personal`), so long notes on a
topic cannot crowd out a short record on it. With `[recall] lexical_weight` above
0, BM25 ranks are mixed in.
When Ollama or the vectors cannot be used, recall says why on stderr and ranks
by BM25 over the index. With no index at all it falls back to the stem search
that `--lexical` asks for directly.

Stem search matches stemmed terms (see docket.stem): every note that contains
at least one query term is a hit, scored by how many distinct terms it
contains, and hits are sorted by score descending, so a note matching one of
two terms still appears, below one matching both. Stop words and one-character
tokens are ignored. `[recall.aliases]` in config.toml (short = "phrase")
expands both ways, on context records only: a record saying "sr" counts as
saying "successor representation" and vice versa. Records are terse and derive
from branch slugs, so they need it; personal notes are prose that spells things
out, so they match on literal stems, where expansion would only cost precision.

Context records are reported by frontmatter only: id, status, title, scope,
path. The body is never printed; `--full <id>` prints one whole record.

Stem results are hard-tiered: every context record first, under its own header,
then personal notes under theirs. A record matching one of two terms ranks
above a note matching both: one is a verdict, the other a mention. Personal
notes are capped at PERSONAL_CAP by default. Within a tier, up to
FULL_FORMAT_MAX_HITS shown hits print in full; more print one compact line
each. CAP bounds rendered lines as a backstop, never hits. Whenever a tier
is cut, a count line says how many were shown, so the result is never
silent. `--all` lifts both caps, and the per-hub limits of semantic results.

With no `--hub`, the hubs come from $DOCKET_RECALL_HUB, so each harness can set
its own default. `--unattended` searches context only whatever it says.

Every search path drops notes covered by a hub's .docketignore or marked
`docket: false`. `--hub` picks the hubs. `--scope project` keeps the named
project's records, every project's gotchas and findings, and personal notes;
`--scope isolated` keeps that project's records and nothing else.

This module has no write path: it imports no write helper and the index is
opened read-only. tests/test_recall.py asserts both. It never reads stdin.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from docket import frontmatter as fm
from docket import index
from docket.config import Config, DocketError
from docket.notes import (
    EXCLUDED_LINE,
    Record,
    attended_flag,
    ignore_patterns,
    iter_markdown,
    load_records,
    matches_attended,
)
from docket.notes import hidden as is_hidden
from docket.stem import stem

UNATTENDED = "UNATTENDED"  # caps, so it survives a dot-separated lowercase line
CAP = 60  # rendered lines; room for two tiers of five full-format hits
PERSONAL_CAP = 5
FULL_FORMAT_MAX_HITS = 5
LINE_WIDTH = 120
COMPACT_WIDTH = 72
CONTEXT_LINES = 1  # lines shown either side of a personal-root match
K_CONTEXT = 5  # files a semantic recall shows per hub
K_PERSONAL = 3
HUB_ENV = "DOCKET_RECALL_HUB"
STOP_WORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "to",
        "with",
    ]
)
_TOKEN = re.compile(r"[a-z0-9]+")


HUB_CHOICES = ("personal", "context", "both")
SCOPE_CHOICES = ("all", "project", "isolated")
CROSS_PROJECT = frozenset(["Gotchas", "Findings"])  # knowledge meant to travel

Alias = tuple[str, frozenset[str]]  # (short stem, phrase stems)


@dataclass(frozen=True)
class Filter:
    hub: str = "both"
    scope: str = "all"
    project: str = ""

    def searches(self, hub: str) -> bool:
        # A personal note belongs to no project, so isolation cannot vouch for it.
        if hub == "personal" and self.scope == "isolated":
            return False
        return self.hub in ("both", hub)

    def admits(self, record: Record | None) -> bool:
        """Whether a context note is in scope. A note that is not a record has
        no project, so it is only in scope "all"."""
        if self.scope == "all":
            return True
        if record is None:
            return False
        if (record.project or "").lower() == self.project.lower():
            return True
        return self.scope == "project" and record.category in CROSS_PROJECT

    def tag(self) -> str:
        parts = []
        if self.scope != "all":
            parts.append(f"{self.scope} scope: {self.project}")
        if self.hub != "both":
            parts.append(f"{self.hub} hub only")
        return f" [{'; '.join(parts)}]" if parts else ""


@dataclass(frozen=True)
class Hit:
    root: str  # "context" sorts before "personal"
    key: str
    score: int
    compact: str
    full: tuple[str, ...]
    unattended: bool = False  # written by a process with no human behind it
    data: dict = field(default_factory=dict, compare=False)  # the --json form


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def _stems(text: str) -> set[str]:
    return {stem(tok) for tok in _tokens(text)}


def _aliases(cfg: Config) -> list[Alias]:
    pairs: list[Alias] = []
    for short, phrase in cfg.recall.aliases:
        short_stems = [stem(t) for t in _tokens(short)]
        phrase_stems = frozenset(
            stem(t) for t in _tokens(phrase) if len(t) >= 2 and t not in STOP_WORDS
        )
        if len(short_stems) == 1 and phrase_stems:
            pairs.append((short_stems[0], phrase_stems))
    return pairs


def _expand(stems: set[str], aliases: list[Alias]) -> set[str]:
    """Stems plus every alias equivalent: short form implies the phrase's stems,
    the full phrase implies the short form."""
    out = set(stems)
    for short, phrase in aliases:
        if short in stems:
            out |= phrase
        if phrase <= stems:
            out.add(short)
    return out


def query_terms(query: str) -> list[str]:
    """Distinct stemmed query terms, in order; stop words and 1-char tokens dropped."""
    terms: list[str] = []
    for tok in _tokens(query):
        if len(tok) < 2 or tok in STOP_WORDS:
            continue
        s = stem(tok)
        if s not in terms:
            terms.append(s)
    if not terms:
        raise DocketError("recall needs at least one searchable word, or --full <id>")
    return terms


def _clip(line: str, width: int = LINE_WIDTH) -> str:
    line = line.rstrip()
    return line if len(line) <= width else line[: width - 1].rstrip() + "…"


def _score_tag(score: int, n_terms: int) -> str:
    return f" · matched {score}/{n_terms}" if n_terms > 1 else ""


def _record_data(record: Record, root: Path) -> dict:
    scope = record.fields.get("scope") or []
    return {
        "hub": "context",
        "path": record.path.relative_to(root).as_posix(),
        "id": record.docket_id,
        "title": record.title,
        "status": record.status,
        "scope": scope if isinstance(scope, list) else [scope],
        "unattended": attended_flag(record) is False,
    }


def _record_hit(
    record: Record, root: Path, terms: list[str], aliases: list[Alias]
) -> Hit | None:
    present = _expand(_stems(record.text), aliases)
    score = sum(1 for t in terms if t in present)
    if score == 0:
        return None
    ident = record.docket_id or record.path.stem
    status = record.status or "-"
    tag = _score_tag(score, len(terms))
    scope = record.fields.get("scope") or []
    if not isinstance(scope, list):
        scope = [scope]
    parts = [f"[context] {ident}", record.category, record.project, f"status: {status}"]
    if attended_flag(record) is False:
        parts.append(UNATTENDED)
    full = [" · ".join(p for p in parts if p) + tag, "  " + _clip(record.title)]
    if scope:
        full.append("  scope: " + ", ".join(str(s) for s in scope))
    full.append("  " + record.path.relative_to(root).as_posix())
    mark = f" · {UNATTENDED}" if attended_flag(record) is False else ""
    compact = (
        f"[context] {ident} · status: {status}{mark} · "
        f"{_clip(record.title, COMPACT_WIDTH)}{tag}"
    )
    return Hit(
        "context",
        ident.lower(),
        score,
        compact,
        tuple(full),
        unattended=attended_flag(record) is False,
        data=_record_data(record, root) | {"score": score},
    )


def _best_line(terms: list[str], lines: list[str], aliases: list[Alias]) -> int | None:
    """Index of the line holding the most query terms; earliest wins ties."""
    best, best_score = None, 0
    for idx, line in enumerate(lines):
        present = _expand(_stems(line), aliases)
        score = sum(1 for t in terms if t in present)
        if score > best_score:
            best, best_score = idx, score
    return best


def _personal_hit(
    path: Path,
    root: Path,
    terms: list[str],
    aliases: list[Alias],
    patterns: tuple[str, ...],
) -> Hit | None:
    text = path.read_text(encoding="utf-8", errors="replace")
    if is_hidden(path, root, text, patterns):
        return None
    present = _expand(_stems(path.stem + "\n" + text), aliases)
    score = sum(1 for t in terms if t in present)
    if score == 0:
        return None
    lines = text.splitlines()
    idx = _best_line(terms, lines, aliases)
    if idx is None:  # only the file name matched
        shown, where = [line for line in lines if line.strip()][:1], ""
    else:
        lo = max(0, idx - CONTEXT_LINES)
        hi = min(len(lines), idx + CONTEXT_LINES + 1)
        shown, where = lines[lo:hi], f":{idx + 1}"
    rel = path.relative_to(root).as_posix()
    tag = _score_tag(score, len(terms))
    full = [f"[personal] {rel}{where}{tag}"]
    full.extend("  > " + _clip(line) for line in shown)
    matched = lines[idx].strip() if idx is not None else (shown[0] if shown else "")
    compact = f"[personal] {rel}{where} · {_clip(matched, COMPACT_WIDTH)}{tag}"
    data = {
        "hub": "personal",
        "path": rel,
        "score": score,
        "line": None if idx is None else idx + 1,
        "snippet": _clip(matched),
    }
    return Hit("personal", rel.lower(), score, compact, tuple(full), data=data)


def _full_record(cfg: Config, docket_id: str) -> str:
    wanted = docket_id.strip().lower()
    records, _ = load_records(cfg.context)
    for record in records:
        if (record.docket_id or "").lower() == wanted:
            rel = record.path.relative_to(cfg.context).as_posix()
            head = f"[context] {rel}"
            patterns = ignore_patterns(cfg.context)
            if is_hidden(record.path, cfg.context, record.text, patterns):
                head += f"\n{EXCLUDED_LINE}"
            return f"{head}\n{record.text.rstrip()}"
    raise DocketError(f"no context record with docket_id {docket_id}")


def _unattended_note(marked: int) -> str:
    noun = "record" if marked == 1 else "records"
    return (
        f"note: {marked} {noun} marked {UNATTENDED} — written by a "
        "scheduled or autonomous process. No human read the work behind "
        "them, so treat them as unreviewed."
    )


def _scope_tag(attended: bool | None) -> str:
    if attended is None:
        return ""
    return (
        f" [{'attended' if attended else UNATTENDED} records only; "
        "personal notes not searched]"
    )


def _check_filter(cfg: Config, where: Filter) -> None:
    if where.hub not in HUB_CHOICES or where.scope not in SCOPE_CHOICES:
        raise DocketError("unknown --hub or --scope value")
    if where.scope == "all":
        if where.project:
            raise DocketError("--project needs --scope project or isolated")
        return
    if not where.project:
        raise DocketError(f"--scope {where.scope} needs --project <Anchor>")
    if where.scope == "isolated" and where.hub == "personal":
        raise DocketError("--scope isolated searches no personal notes")
    wanted = where.project.lower()
    records, _ = load_records(cfg.context)
    if (
        not any((r.project or "").lower() == wanted for r in records)
        and not (cfg.context / f"{where.project}.md").is_file()
    ):
        raise DocketError(f"no project anchor named {where.project}")


def _context_record(path: Path, text: str) -> Record | None:
    try:
        fm_text, body = fm.split(text)
        if fm_text is None:
            return None
        return Record(path, fm.parse(fm_text), fm_text, body, text)
    except fm.MalformedFrontmatter:
        return None


def _semantic_hit(
    cfg: Config,
    found: index.FileHit,
    terms: list[str],
    attended: bool | None,
    where_in: Filter,
    patterns: dict[str, tuple[str, ...]],
) -> tuple[dict, list[str]] | None:
    """(json form, rendered lines) for one ranked file, or None when it is gone,
    private or filtered out. The file is re-read here, so a note made private
    after the last `docket index` is already hidden."""
    if not where_in.searches(found.hub):
        return None
    root = cfg.roots[found.hub]
    if not found.path.is_file() or not found.path.is_relative_to(root):
        return None
    text = found.path.read_text(encoding="utf-8", errors="replace")
    if is_hidden(found.path, root, text, patterns[found.hub]):
        return None
    record = _context_record(found.path, text) if found.hub == "context" else None
    if found.hub == "context" and not where_in.admits(record):
        return None
    if attended is not None and (
        record is None or not matches_attended(record, attended)
    ):
        return None
    tag = f"[{found.hub}] {found.score:.3f}"
    if record is not None:
        data = _record_data(record, root) | {"score": round(found.score, 4)}
        head = [tag, record.docket_id or record.path.stem, record.category]
        head += [record.project, f"status: {record.status or '-'}"]
        if data["unattended"]:
            head.append(UNATTENDED)
        lines = [" · ".join(p for p in head if p), "  " + _clip(record.title)]
        if data["scope"]:
            lines.append("  scope: " + ", ".join(str(s) for s in data["scope"]))
        lines.append("  " + data["path"])
        return data, lines
    rows = text.splitlines()
    best = _best_line(terms, rows, [])
    snippet = rows[best].strip() if best is not None else found.chunk
    data = {
        "hub": found.hub,
        "path": found.path.relative_to(root).as_posix(),
        "score": round(found.score, 4),
        "line": None if best is None else best + 1,
        "snippet": _clip(snippet),
    }
    where = "" if best is None else f":{best + 1}"
    return data, [f"{tag} · {data['path']}{where}", "  > " + data["snippet"]]


def _semantic(
    cfg: Config,
    query: str,
    *,
    limits: dict[str, int | None],
    attended: bool | None,
    where: Filter,
    as_json: bool,
    warn: Callable[[str], None],
) -> str:
    result = index.search(cfg, query)
    if result.fallback:
        warn(f"{result.fallback}; falling back to BM25 over the index")
    if result.stale:
        warn(f"index is stale ({result.stale} notes changed); run `docket index`")
    terms = [stem(t) for t in _tokens(query) if len(t) >= 2 and t not in STOP_WORDS]
    patterns = {
        hub: ignore_patterns(root)
        for hub, root in cfg.roots.items()
        if hub in index.HUBS
    }
    ranked: dict[str, list[tuple[dict, list[str]]]] = {hub: [] for hub in index.HUBS}
    for found in result.hits:
        if len(ranked[found.hub]) == limits[found.hub]:
            continue
        hit = _semantic_hit(cfg, found, terms, attended, where, patterns)
        if hit is not None:
            ranked[found.hub].append(hit)
    context, personal = ranked["context"], ranked["personal"]
    if as_json:
        return _json(
            query,
            result.mode,
            [data for data, _ in context],
            [data for data, _ in personal],
        )
    scope = where.tag() + _scope_tag(attended)
    if not context and not personal:
        return f'no hits for "{query}"{scope}'
    lines = [
        f"top {len(context)} context record(s), {len(personal)} personal note(s) "
        f'for "{query}" ({result.mode}){scope}'
    ]
    for hub, noun in (("context", "context records"), ("personal", "personal notes")):
        if not ranked[hub]:
            continue
        lines.append(f"## {noun} ({len(ranked[hub])})")
        for _, block in ranked[hub]:
            lines.extend(block)
    marked = sum(1 for data, _ in context if data.get("unattended"))
    if marked:
        lines.append(_unattended_note(marked))
    return "\n".join(lines)


def _json(query: str, mode: str, context: list[dict], personal: list[dict]) -> str:
    payload = {"query": query, "mode": mode, "context": context, "personal": personal}
    return json.dumps(payload, indent=2)


def find_hits(
    cfg: Config,
    terms: list[str],
    attended: bool | None = None,
    where: Filter | None = None,
) -> list[Hit]:
    where = where or Filter()
    aliases = _aliases(cfg)
    hits: list[Hit] = []
    records, _ = load_records(cfg.context)
    hidden = ignore_patterns(cfg.context)
    for record in records if where.searches("context") else []:
        if not matches_attended(record, attended) or not where.admits(record):
            continue
        if is_hidden(record.path, cfg.context, record.text, hidden):
            continue
        hit = _record_hit(record, cfg.context, terms, aliases)
        if hit is not None:
            hits.append(hit)
    personal = cfg.roots.get("personal")
    # An attendance filter is a question only a docket record can answer, so the
    # personal tier drops out entirely rather than returning notes the filter
    # never actually tested.
    if (
        attended is None
        and where.searches("personal")
        and personal is not None
        and personal.is_dir()
    ):
        hidden = ignore_patterns(personal)
        for path in iter_markdown(personal):
            # literal stems only
            hit = _personal_hit(path, personal, terms, [], hidden)
            if hit is not None:
                hits.append(hit)
    hits.sort(key=lambda h: (-h.score, h.root, h.key))
    return hits


def _lexical(
    cfg: Config,
    query: str,
    *,
    show_all: bool,
    attended: bool | None,
    where: Filter,
    as_json: bool,
    cap: int,
) -> str:
    terms = query_terms(query)
    hits = find_hits(cfg, terms, attended, where)
    if as_json:
        return _json(
            query,
            "lexical",
            [hit.data for hit in hits if hit.root == "context"],
            [hit.data for hit in hits if hit.root == "personal"],
        )
    scope = where.tag() + _scope_tag(attended)
    if not hits:
        return f'no hits for "{query}"{scope}'
    context = [hit for hit in hits if hit.root == "context"]
    personal = [hit for hit in hits if hit.root == "personal"]
    lines = [
        f'{len(hits)} hit(s) for "{query}": {len(context)} context record(s), '
        f"{len(personal)} personal note(s){scope}"
    ]
    tiers = (
        (context, "context records", None),
        (personal, "personal notes", PERSONAL_CAP),
    )
    for tier_hits, noun, tier_cap in tiers:
        if not tier_hits:
            continue
        lines.append(f"## {noun} ({len(tier_hits)})")
        limit = len(tier_hits)
        if tier_cap is not None and not show_all:
            limit = min(tier_cap, limit)
        compact = limit > FULL_FORMAT_MAX_HITS
        shown = 0
        for hit in tier_hits[:limit]:
            block = [hit.compact] if compact else list(hit.full)
            if not show_all and len(lines) + len(block) > cap - 1:
                break
            lines.extend(block)
            shown += 1
        if shown < len(tier_hits):
            lines.append(
                f"{len(tier_hits)} {noun}, showing {shown} — refine the query "
                "or use --all"
            )
    marked = sum(1 for hit in hits if hit.unattended)
    if marked:
        lines.append(_unattended_note(marked))
    return "\n".join(lines)


def _default_hub(attended: bool | None) -> str:
    """The hubs to search when --hub is not given."""
    if attended is False:
        return "context"
    value = os.environ.get(HUB_ENV, "").strip() or "both"
    if value not in HUB_CHOICES:
        raise DocketError(f"{HUB_ENV} must be one of: {', '.join(HUB_CHOICES)}")
    return value


def _warn(message: str) -> None:
    print(f"docket: {message}", file=sys.stderr)


def run_recall(
    cfg: Config,
    query: str | None,
    *,
    full: str | None = None,
    show_all: bool = False,
    attended: bool | None = None,
    cap: int = CAP,
    lexical: bool = False,
    k: int | None = None,
    k_context: int | None = None,
    k_personal: int | None = None,
    as_json: bool = False,
    hub: str | None = None,
    scope: str = "all",
    project: str | None = None,
) -> str:
    where = Filter(hub or "both", scope, (project or "").strip())
    if full:
        if where != Filter():
            raise DocketError("--hub, --scope and --project do not apply to --full")
        if as_json:
            raise DocketError("--json does not apply to --full")
        return _full_record(cfg, full)
    if not query or not query.strip():
        raise DocketError("recall needs a query, or --full <id>")
    limits: dict[str, int | None] = {}
    for name, own, default in (
        ("context", k_context, K_CONTEXT),
        ("personal", k_personal, K_PERSONAL),
    ):
        flag, value = (f"--k-{name}", own) if own is not None else ("--k", k)
        if value is not None and value < 1:
            raise DocketError(f"{flag} must be at least 1")
        limits[name] = None if show_all else default if value is None else value
    # Resolved after --full, which takes no hub and must work with the env var set.
    where = replace(where, hub=hub or _default_hub(attended))
    _check_filter(cfg, where)
    if not lexical:
        try:
            return _semantic(
                cfg,
                query,
                limits=limits,
                attended=attended,
                where=where,
                as_json=as_json,
                warn=_warn,
            )
        except index.IndexUnavailable as exc:
            _warn(f"{exc}; falling back to stem search")
    return _lexical(
        cfg,
        query,
        show_all=show_all,
        attended=attended,
        where=where,
        as_json=as_json,
        cap=cap,
    )
