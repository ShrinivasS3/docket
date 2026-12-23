"""docket chat save: write chat-C<NNNN>-<slug>.md from a summary file that holds
the five required sections, and list it on its thread."""

from __future__ import annotations

import re

from docket import frontmatter as fm
from docket import gitinfo
from docket import records as rec
from docket.config import Config, DocketError
from docket.fsio import write_text
from docket.notes import Record, load_records, next_number, slugify, today

CATEGORY = "Chats"
ID_PREFIX = "C"
SECTIONS = ("Question", "Notes used", "Findings", "Decisions", "Open questions")
TITLE_WIDTH = 80

_HEADING = re.compile(r"^##[ \t]+(.*?)[ \t]*$")
_FENCE = re.compile(r"^[ \t]*(```|~~~)")


def sections(text: str) -> list[tuple[str, list[str]]]:
    """(heading, lines) for each `## ` section. Headings in code fences are text."""
    found: list[tuple[str, list[str]]] = []
    fence = ""
    for line in text.split("\n"):
        mark = _FENCE.match(line)
        if mark:
            fence = "" if fence == mark.group(1) else fence or mark.group(1)
        heading = None if fence or mark else _HEADING.match(line)
        if heading:
            found.append((heading.group(1), []))
        elif found:
            found[-1][1].append(line)
    return found


def check_sections(found: list[str]) -> None:
    if found == list(SECTIONS):
        return
    missing = [name for name in SECTIONS if name not in found]
    extra = [name for name in found if name not in SECTIONS]
    problems = []
    if missing:
        problems.append("missing: " + ", ".join(f"## {n}" for n in missing))
    if extra:
        problems.append("unexpected: " + ", ".join(f"## {n}" for n in extra))
    if not problems:
        problems.append("out of order or repeated")
    raise DocketError(
        "chat summary "
        + "; ".join(problems)
        + ". It needs exactly these sections, in order: "
        + ", ".join(f"## {n}" for n in SECTIONS)
    )


def _title(question: list[str]) -> str:
    for line in question:
        text = " ".join(line.lstrip("#>-* \t").split())
        if text:
            if len(text) <= TITLE_WIDTH:
                return text
            return text[: TITLE_WIDTH - 1].rstrip() + "…"
    raise DocketError("## Question is empty: the chat takes its title from it")


def _origin(cfg: Config, thread: Record) -> str:
    """`context:<thread file>@<context HEAD>`, or "" when there is no HEAD."""
    try:
        head = gitinfo.run_git(cfg.context, "rev-parse", "--short", "HEAD").strip()
    except DocketError:
        return ""
    return f"context:{thread.path.relative_to(cfg.context).as_posix()}@{head}"


def _list_on_thread(
    cfg: Config, thread: Record, chat_id: str, *, dry_run: bool
) -> None:
    """Append the chat id to the thread's `chats:`; the body is left alone."""
    chats = thread.fields.get("chats") or []
    if not isinstance(chats, list):
        chats = [chats]
    if chat_id in chats:
        return
    fm_text = fm.set_field(thread.fm_text, "chats", [*chats, chat_id])
    write_text(cfg, thread.path, thread.with_frontmatter(fm_text), dry_run=dry_run)


def run_chat_save(
    cfg: Config,
    *,
    project: str,
    file: str,
    harness: str,
    model: str,
    thread: str | None = None,
    unattended: bool = False,
    dry_run: bool = False,
) -> str:
    harness = rec.one_line(harness, "--harness")
    model = rec.one_line(model, "--model")
    project = rec.anchor_name(cfg, project)
    body = rec.read_input(file).strip("\n")
    found = sections(body)
    check_sections([name for name, _ in found])
    title = _title(found[0][1])

    records, _ = load_records(cfg.context)
    # Every refusal happens before the first write.
    parent = rec.find_record(records, thread, "Threads") if thread else None
    prefix = "[dry-run] " if dry_run else ""
    for record in records:
        if (
            record.category == CATEGORY
            and record.project == project
            and record.body.strip("\n") == body
        ):
            if parent is not None:
                _list_on_thread(cfg, parent, record.docket_id or "", dry_run=dry_run)
            return f"{prefix}unchanged  {record.path.name}: chat already saved"

    rec.ensure_anchors(cfg, [CATEGORY, project], dry_run=dry_run)
    docket_id = f"{ID_PREFIX}{next_number(records, ID_PREFIX):04d}"
    fields = {
        **rec.link_fields(CATEGORY, project),
        "docket_id": docket_id,
        "title": title,
        "created": today(),
        **rec.provenance(harness, model, _origin(cfg, parent) if parent else ""),
        **cfg.identity.fields(unattended),
    }
    path = cfg.context / f"chat-{docket_id}-{slugify(title, 50)}.md"
    write_text(cfg, path, fm.render(fields) + "\n" + body + "\n", dry_run=dry_run)
    if parent is not None:
        _list_on_thread(cfg, parent, docket_id, dry_run=dry_run)
    return f"{prefix}created  {path.name}"
