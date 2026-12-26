"""docket paper: a paper to read, as paper-P<NNNN>-<slug>.md: Unread -> Read or
Skipped. One record per paper across all projects: the same URL, arXiv id or DOI
is refused."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from docket import frontmatter as fm
from docket import records as rec
from docket.config import Config, DocketError, Refused
from docket.fsio import write_text
from docket.notes import (
    Record,
    load_records,
    load_visible,
    next_number,
    slugify,
    to_date,
    today,
)

CATEGORY = "Papers"
ID_PREFIX = "P"
STATUSES = ("Unread", "Read", "Skipped")

_ARXIV_ID = r"(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})"
_ARXIV = re.compile(
    r"(?i:arxiv\.org/(?:abs|pdf|html|format)/|alphaxiv\.org/(?:abs|pdf)/|"
    r"huggingface\.co/papers/|10\.48550/arxiv\.)" + _ARXIV_ID
)
_DOI = re.compile(r"10\.\d{4,9}/[^\s?&#]+")
_DOI_PAGE = re.compile(r"(/(full|pdf|epdf|abstract|meta))+$")
_PREPRINT_VERSION = re.compile(r"(v\d+)?(\.full(-text)?)?(\.pdf)?$")


def arxiv_id(url: str) -> str:
    """The arXiv id a URL names, without its version, or ""."""
    match = _ARXIV.search(unquote(url))
    return match.group(1).lower() if match else ""


def doi(url: str) -> str:
    """The DOI inside a URL, lower-cased as DOIs ignore case, or ""."""
    match = _DOI.search(unquote(url))
    if not match:
        return ""
    found = _DOI_PAGE.sub("", match.group().rstrip("/.").lower()).removesuffix(".pdf")
    if found.startswith("10.1101/"):  # bioRxiv and medRxiv put a version in URLs
        found = _PREPRINT_VERSION.sub("", found)
    return found


def _address(url: str) -> str:
    """A URL without what does not change the page: scheme, www., a trailing
    slash, the fragment and utm_ tracking."""
    parts = urlsplit(url)
    host = parts.netloc.lower().removeprefix("www.")
    query = urlencode(
        [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if not k.startswith("utm_")
        ]
    )
    return f"{host}{parts.path.rstrip('/')}?{query}"


def _keys(url: str) -> set[tuple[str, str]]:
    found = {("URL", _address(url))}
    if paper := arxiv_id(url):
        found.add(("arXiv id", paper))
    elif paper := doi(url):
        found.add(("DOI", paper))
    return found


def run_paper_add(
    cfg: Config,
    *,
    url: str,
    title: str,
    project: str,
    idea: str | None = None,
    why: str | None = None,
    harness: str | None = None,
    model: str | None = None,
    unattended: bool = False,
    dry_run: bool = False,
) -> str:
    url = (url or "").strip()
    parts = urlsplit(url)
    if (
        parts.scheme not in ("http", "https")
        or not parts.netloc
        or url.split() != [url]
    ):
        raise DocketError("--url must be an http or https address")
    title = rec.one_line(title, "--title")
    why = rec.one_line(why, "--why", required=False)
    project = rec.anchor_name(cfg, project)
    prefix = "[dry-run] " if dry_run else ""
    wanted = _keys(url)
    # locked, so two adds at once cannot file one paper twice or share an id
    with rec.locked(cfg.context):
        records, _ = load_records(cfg.context)
        for record in records:
            if record.category != CATEGORY:
                continue
            same = wanted & _keys(fm.get_field(record.fields, "url") or "")
            if same:
                kind = sorted(k for k, _ in same)[0]
                raise Refused(
                    f"{record.docket_id} already has this {kind} "
                    f"({record.path.name}); nothing written"
                )
        if idea:
            idea = rec.find_record(records, idea, "Ideas").docket_id
        rec.ensure_anchors(cfg, [CATEGORY, project, "Unread"], dry_run=dry_run)
        number = next_number(records, ID_PREFIX, cfg.identity.id_block)
        docket_id = f"{ID_PREFIX}{number:04d}"
        fields = {
            **rec.link_fields(CATEGORY, project),
            "status": fm.wikilink("Unread"),
            "docket_id": docket_id,
            "title": title,
            "url": url,
            "arxiv_id": arxiv_id(url),
            "doi": "" if arxiv_id(url) else doi(url),
            "idea": idea or "",
            "created": today(),
            **rec.provenance(
                rec.one_line(harness, "--harness", required=False),
                rec.one_line(model, "--model", required=False),
            ),
            **cfg.identity.fields(unattended),
        }
        path = cfg.context / f"paper-{docket_id}-{slugify(title, 50)}.md"
        # recall indexes the body, not the frontmatter, so the reason goes here
        body = "\n\n".join(part for part in (why, f"<{url}>") if part)
        write_text(cfg, path, fm.render(fields) + "\n" + body + "\n", dry_run=dry_run)
    return f"{prefix}created  {path.name}"


def newest_first(records: list[Record]) -> list[Record]:
    return sorted(
        records,
        key=lambda r: (str(to_date(r.fields.get("created")) or ""), r.docket_id or ""),
        reverse=True,
    )


def run_paper_list(
    cfg: Config, *, project: str | None = None, status: str | None = None
) -> str:
    if status and status.capitalize() not in STATUSES:
        raise DocketError(f"--status must be one of {', '.join(STATUSES).lower()}")
    wanted = (project or "").strip().lower()
    found = newest_first(
        [
            r
            for r in load_visible(cfg.context)
            if r.category == CATEGORY
            and (not wanted or (r.project or "").lower() == wanted)
            and (not status or r.status == status.capitalize())
        ]
    )
    if not found:
        return "papers: none"
    lines = [f"papers: {len(found)}"]
    for r in found:
        lines.append(f"{r.docket_id}  {r.status}  {r.project}  {r.title}")
        lines.append(f"  {fm.get_field(r.fields, 'url')}")
    return "\n".join(lines)


def run_paper_mark(cfg: Config, docket_id: str, status: str) -> str:
    after = status.capitalize()
    records, _ = load_records(cfg.context)
    record = rec.find_record(records, docket_id, CATEGORY)
    if record.status == after:
        return f"unchanged  {record.path.name}: already {after}"
    # a slip can be corrected: Read and Skipped move to each other too
    return rec.transition(
        cfg, docket_id, CATEGORY, before=record.status, after=after, updates={}
    )
