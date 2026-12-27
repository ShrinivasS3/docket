"""What `docket hq` knows about each area, assembled from files only.

An area is one entry of areas.yaml. Its events are dated facts that someone
worked on it: commits of its repos, context records that link its anchor,
personal notes matching its globs or tags, and changes under its folders. The
status follows from the event dates and from whether anything is left open.

No model call, no network, no stdin, and no write: both vaults are only read.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import yaml

from docket import frontmatter as fm
from docket import gitinfo
from docket.commands.brief import LEDGERS, _run_row, pick_idea
from docket.commands.chat import sections
from docket.commands.inbox import age_key
from docket.commands.paper import newest_first
from docket.config import Config, DocketError
from docket.decision import decision_line, last_decision
from docket.notes import (
    Record,
    hidden,
    ignore_patterns,
    ignored,
    iter_markdown,
    load_visible,
    project_id,
    to_date,
)

KINDS = ("research", "course", "work", "hobby")
HUBS = ("lab", "personal")
STATUSES = ("hot", "warm", "stalled", "cold")
AREA_KEYS = ("name", "kind", "hub", "repo", "anchor", "notes", "folders", "habit")

HOT_DAYS = 7  # last event at most this old, and HOT_EVENTS within HOT_WINDOW
HOT_WINDOW = 14
HOT_EVENTS = 3
WARM_DAYS = 21
STALLED_DAYS = 60

# A personal-vault commit touching more files than this is an import or a
# restructure, not work on any one of them.
BULK_FILES = 20
NOTE_SKIP_DIRS = ("Templates", "Attachments")
PLAN_FILE = "IMPLEMENTATION_PLAN.md"
TODO_KIND = "todo"  # a note of to-dos: planned work, so never evidence of work

_UNCHECKED = re.compile(r"^\s*[-*] \[ \]\s+(.+)$", re.M)
_TAG = re.compile(r"(?<![\w/&#])#([A-Za-z][\w/-]*)")
_NOTHING = re.compile(r"^(none|n/a|nothing)\b\.?$", re.I)


@dataclass(frozen=True)
class Area:
    name: str
    kind: str
    hub: str
    repos: tuple[str, ...] = ()
    anchor: str = ""
    notes: tuple[str, ...] = ()
    folders: tuple[str, ...] = ()
    habit: object = None


@dataclass(frozen=True)
class Commit:
    sha: str
    stamp: int
    date: dt.date
    subject: str
    repo: Path


@dataclass(frozen=True)
class Note:
    path: Path
    rel: str
    tags: frozenset[str]
    dates: frozenset[dt.date]
    kind: str = ""
    body: str = ""


def _strings(value: object, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    items = value if isinstance(value, list) else [value]
    if not all(isinstance(i, str) and i.strip() for i in items):
        raise DocketError(f"{where} must be a string or a list of strings")
    return tuple(i.strip() for i in items)


def read_yaml(path: Path) -> object:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        raise DocketError(f"{path} is not valid YAML: {exc}") from exc


def load_areas(path: Path) -> list[Area]:
    data = read_yaml(path)
    if isinstance(data, dict):
        data = data.get("areas")
    if not isinstance(data, list) or not data:
        raise DocketError(f"{path}: expected a list of areas")
    areas: list[Area] = []
    for number, entry in enumerate(data, 1):
        where = f"{path}: area {number}"
        if not isinstance(entry, dict):
            raise DocketError(f"{where} is not a mapping")
        name = str(entry.get("name") or "").strip()
        if not name:
            raise DocketError(f"{where} has no name")
        where = f"{path}: {name}"
        unknown = sorted(str(k) for k in set(entry) - set(AREA_KEYS))
        if unknown:
            raise DocketError(f"{where}: unknown key {', '.join(unknown)}")
        if entry.get("kind") not in KINDS:
            raise DocketError(f"{where}: kind must be one of {', '.join(KINDS)}")
        if entry.get("hub") not in HUBS:
            raise DocketError(f"{where}: hub must be one of {', '.join(HUBS)}")
        if any(a.name == name for a in areas):
            raise DocketError(f"{where}: listed twice")
        areas.append(
            Area(
                name=name,
                kind=entry["kind"],
                hub=entry["hub"],
                repos=_strings(entry.get("repo"), f"{where}: repo"),
                anchor=str(entry.get("anchor") or "").strip(),
                notes=_strings(entry.get("notes"), f"{where}: notes"),
                folders=_strings(entry.get("folders"), f"{where}: folders"),
                habit=entry.get("habit"),
            )
        )
    return areas


def status_of(dates: list[dt.date], now: dt.date, is_open: bool) -> str:
    """Hot, warm, stalled or cold. A date in the future counts as today."""
    ages = [max((now - d).days, 0) for d in dates]
    if not ages:
        return "cold"
    last = min(ages)
    if last <= HOT_DAYS:
        recent = sum(1 for age in ages if age <= HOT_WINDOW)
        return "hot" if recent >= HOT_EVENTS else "warm"
    if last <= WARM_DAYS:
        return "warm"
    if last <= STALLED_DAYS and is_open:
        return "stalled"
    return "cold"


def _log(repo: Path, *args: str) -> str:
    try:
        return gitinfo.run_git(repo, "-c", "core.quotepath=off", "log", *args)
    except DocketError:
        return ""  # unborn HEAD


def _housekeeping(files: list[str], patterns: tuple[str, ...]) -> bool:
    """Whether every changed file matches, in .docketignore syntax. An empty
    commit changes nothing, so it matches nothing."""
    root = Path("/")
    return bool(files) and all(ignored(root / f, root, patterns) for f in files)


def commits(
    repo: Path, pathspec: str = "", *, ignore: tuple[str, ...] = ()
) -> list[Commit]:
    """Commits on any branch, without the ones no human stood behind and the
    ones whose changed files all match `ignore`."""
    out = _log(
        repo,
        "--format=%x1e%H%x00%ct%x00%cs%x00%(trailers:key=Attended,valueonly,"
        "separator=%x2C)%x00%s%x00",
        "--name-only",
        # every file the commit changed, also when a pathspec picked the commit
        "--full-diff",
        "--no-renames",  # a rename away from real work must show both names
        "--diff-merges=first-parent",  # a merge changes what it brought in
        "--branches",
        "--remotes",
        "HEAD",
        "--",
        *([pathspec] if pathspec else []),
    )
    found = []
    for chunk in out.split("\x1e"):
        parts = chunk.strip("\n").split("\0")
        if len(parts) != 6 or "false" in parts[3].lower():
            continue
        sha, stamp, day, _, subject, names = parts
        if _housekeeping([n for n in names.split("\n") if n], ignore):
            continue
        found.append(Commit(sha, int(stamp), to_date(day), subject, repo))
    return found


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def vault_history(vault: Path) -> dict[str, set[dt.date]]:
    """Dates each file of the personal vault was worked on, by relative path.

    Autocommits count here: they are the only history of hand edits, and agents
    never write this vault. Bulk commits do not. Uncommitted files take their
    modification date.
    """
    if not gitinfo.has_git(vault):
        return {}
    dates: dict[str, set[dt.date]] = {}
    for chunk in _log(vault, "--name-only", "--format=%x1e%cs").split("\x1e"):
        lines = [line for line in chunk.split("\n") if line]
        if not lines or len(lines) - 1 > BULK_FILES:
            continue
        day = to_date(lines[0])
        for name in lines[1:]:
            dates.setdefault(_nfc(name), set()).add(day)
    for name in gitinfo.dirty_paths(vault):
        when = gitinfo.oldest_mtime(vault, [name])
        if when:
            dates.setdefault(_nfc(name), set()).add(when)
    return dates


def _note_tags(fields: dict, body: str) -> frozenset[str]:
    raw = fields.get("tags") or []
    raw = raw if isinstance(raw, list) else str(raw).split(",")
    tags = [str(t).strip().lstrip("#") for t in raw] + _TAG.findall(body)
    return frozenset(t.lower() for t in tags if t)


class Sources:
    """Everything read once and shared by all areas."""

    def __init__(self, cfg: Config, now: dt.date):
        self.cfg = cfg
        self.now = now
        # area name -> dates by kind of event, filled as areas are built
        self.evidence: dict[str, dict[str, set[dt.date]]] = {}
        # area name -> what its summary may be written from
        self.material: dict[str, dict] = {}
        self.records = load_visible(cfg.context)
        self._commits: dict[Path, list[Commit]] = {}

    def commits(self, repo: Path) -> list[Commit]:
        if repo not in self._commits:
            self._commits[repo] = commits(repo, ignore=self.cfg.hq.ignore_paths)
        return self._commits[repo]

    @cached_property
    def todo_files(self) -> set[str]:
        """The to-do file and the `kind: todo` notes, by relative path."""
        pad = self.cfg.personal / self.cfg.hq.todo
        found = {_nfc(Path(self.cfg.hq.todo).as_posix())}
        for note in self.notes:
            # samefile: the configured name may differ from the file's in case
            if note.kind == TODO_KIND or (pad.is_file() and note.path.samefile(pad)):
                found.add(note.rel)
        return found

    @cached_property
    def history(self) -> dict[str, set[dt.date]]:
        return vault_history(self.cfg.personal)

    @cached_property
    def notes(self) -> list[Note]:
        """Personal notes, without the private ones."""
        root = self.cfg.personal
        if not root.is_dir():
            return []
        patterns = ignore_patterns(root)
        found = []
        for path in iter_markdown(root):
            relative = path.relative_to(root)
            if set(relative.parts[:-1]) & set(NOTE_SKIP_DIRS):
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:  # dangling symlink
                continue
            if hidden(path, root, text, patterns):
                continue
            try:
                fields, body = fm.load(text)
            except fm.MalformedFrontmatter:
                fields, body = None, text
            fields = fields or {}
            rel = _nfc(relative.as_posix())
            dates = set(self.history.get(rel, ()))
            for key in ("created", "date", "updated"):
                value = fields.get(key)
                when = to_date(value[:10] if isinstance(value, str) else value)
                if when and when <= self.now:  # a planned date is not work done
                    dates.add(when)
            if not gitinfo.has_git(root):
                dates.add(dt.date.fromtimestamp(path.stat().st_mtime))
            found.append(
                Note(
                    path,
                    rel,
                    _note_tags(fields, body),
                    frozenset(dates),
                    str(fields.get("kind") or "").strip().lower(),
                    body,
                )
            )
        return found


def matching_notes(area: Area, sources: Sources) -> list[Note]:
    if not area.notes:
        return []
    tags = [p[1:].lower() for p in area.notes if p.startswith("#")]
    globs = tuple(_nfc(p) for p in area.notes if not p.startswith("#"))
    root = sources.cfg.personal
    return [
        note
        for note in sources.notes
        if note.rel not in sources.todo_files
        and (
            ignored(note.path, root, globs)
            or any(
                t == tag or t.startswith(f"{tag}/") for tag in tags for t in note.tags
            )
        )
    ]


def _links(record: Record, anchor: str) -> bool:
    wanted = f"[[{anchor}]]".lower()
    for value in record.fields.values():
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, str) and item.strip().lower() == wanted:
                return True
    return False


def _folder_events(
    area: Area, sources: Sources, warnings: list[str]
) -> tuple[list[Commit], list[tuple[str, dt.date]]]:
    """(commits under folders in a repo, (key, date) pairs under vault folders)."""
    found: list[Commit] = []
    loose: list[tuple[str, dt.date]] = []
    personal = sources.cfg.personal.resolve()
    for name in area.folders:
        path = Path(name).expanduser()
        if not path.is_absolute():
            path = sources.cfg.projects.expanduser().parent / path
        path = path.resolve()
        top = next((p for p in (path, *path.parents) if gitinfo.has_git(p)), None)
        if not path.is_dir() or top is None:
            warnings.append(f"folder not found in a git repository: {name}")
        elif top == personal:
            prefix = "" if path == top else _nfc(path.relative_to(top).as_posix()) + "/"
            loose += [
                (f"note:{rel}:{day}", day)
                for rel, days in sources.history.items()
                if rel.startswith(prefix) and rel not in sources.todo_files
                for day in days
            ]
        else:
            found += commits(
                top,
                path.relative_to(top).as_posix(),
                ignore=sources.cfg.hq.ignore_paths,
            )
    return found, loose


def section(record: Record, heading: str) -> list[str]:
    for name, lines in sections(record.body):
        if name == heading:
            return [line.strip() for line in lines if line.strip()]
    return []


def _bare(line: str) -> str:
    return re.sub(r"^([-*+]|\d+\.)\s+(\[[ xX]\]\s+)?", "", line)


def _ledger_row(repo: Path) -> str | None:
    for rel in LEDGERS:
        path = repo / rel
        if not path.is_file():
            continue
        rows = [
            r
            for r in path.read_text(encoding="utf-8", errors="replace").splitlines()
            if r.strip() and not r.lstrip().startswith("#")
        ]
        if len(rows) < 2:
            return None
        header = [h.strip().lower() for h in rows[0].split("\t")]
        cells = rows[-1].split("\t")
        if {"metric", "value"} <= set(header):
            return _run_row(header, cells, 80)
        return " ".join(c.strip() for c in cells[:4])
    return None


def open_items(records: list[Record], category: str) -> list[Record]:
    statuses = ("Open", "Taken") if category == "Handoffs" else ("Open",)
    return sorted(
        (r for r in records if r.category == category and r.status in statuses),
        key=age_key,
    )


def _open_gate(record: Record) -> bool:
    return (
        record.category == "Ideas"
        and record.status == "In Progress"
        and bool(fm.get_field(record.fields, "gate"))
        and fm.get_field(record.fields, "verdict") in (None, "", "pending")
    )


def _begin(
    records: list[Record], repos: list[Path], chat: Record | None
) -> dict | None:
    """Where to begin: the first of these that exists."""
    for record in open_items(records, "Handoffs"):
        if record.status == "Open" and fm.get_field(record.fields, "to") == "local":
            return {"source": "handoff", "text": f"{record.docket_id} {record.title}"}
    for record in open_items(records, "Questions"):
        if fm.get_field(record.fields, "for") == "me":
            return {"source": "question", "text": f"{record.docket_id} {record.title}"}
    for repo in repos:
        plan = repo / PLAN_FILE
        if plan.is_file():
            match = _UNCHECKED.search(
                plan.read_text(encoding="utf-8", errors="replace")
            )
            if match:
                return {"source": "plan", "text": match.group(1).strip()}
    if chat:
        for line in section(chat, "Open questions"):
            text = _bare(line)
            if not _NOTHING.match(text):
                return {"source": "chat", "text": text}
    return None


def _gate(left: dict) -> dict | None:
    """With nothing else to begin from, the active idea's gate."""
    gate = left.get("idea", {}).get("gate")
    return {"source": "gate", "text": gate} if gate else None


def build_area(area: Area, sources: Sources, now: dt.date) -> dict:
    cfg = sources.cfg
    warnings: list[str] = []
    repos = []
    for name in area.repos:
        repo = cfg.projects / name
        if gitinfo.has_git(repo):
            repos.append(repo)
        else:
            warnings.append(f"repo not found: {name}")

    worked: list[Commit] = [c for repo in repos for c in sources.commits(repo)]
    in_folders, loose = _folder_events(area, sources, warnings)
    # one commit seen through two checkouts or a folder is one event
    unique = {c.sha: c for c in worked + in_folders}
    dates = [c.date for c in unique.values()]

    records = [r for r in sources.records if area.anchor and _links(r, area.anchor)]
    record_dates = [
        when
        for record in records
        if record.category != "Papers"  # a paper found is not work done
        for key in ("created", "verdict_date")
        if (when := to_date(record.fields.get(key)))
    ]

    notes = matching_notes(area, sources)
    keyed = {f"note:{n.rel}:{day}": day for n in notes for day in n.dates}
    keyed.update(loose)
    sources.evidence[area.name] = {
        "commit": set(dates),
        "record": set(record_dates),
        "note": set(keyed.values()),
    }
    dates += record_dates + list(keyed.values())
    dates = [min(d, now) for d in dates]

    chats = sorted((r for r in records if r.category == "Chats"), key=age_key)
    chat = chats[-1] if chats else None
    last_commit = max(unique.values(), key=lambda c: c.stamp, default=None)
    idea = pick_idea(records, None)
    is_open = (
        any(_open_gate(r) for r in records)
        or bool(open_items(records, "Handoffs"))
        or bool(open_items(records, "Questions"))
    )
    # the ledger of the checkout worked on last
    ordered = sorted(
        repos,
        key=lambda r: max((c.stamp for c in sources.commits(r)), default=0),
        reverse=True,
    )
    dated_notes = [n for n in notes if n.dates]
    note = max(dated_notes, key=lambda n: (max(n.dates), n.rel), default=None)

    left: dict = {}
    if last_commit:
        left["commit"] = {
            "date": last_commit.date.isoformat(),
            "repo": last_commit.repo.name,
            "subject": last_commit.subject,
        }
    if chat:
        decisions = [_bare(line) for line in section(chat, "Decisions")]
        if decisions:
            left["decisions"] = {"id": chat.docket_id, "lines": decisions}
    if idea:
        left["idea"] = {
            "id": idea.docket_id,
            "title": idea.title,
            "gate": fm.get_field(idea.fields, "gate") or "",
            "verdict": fm.get_field(idea.fields, "verdict") or "pending",
            "path": str(idea.path),
        }
    row = next((found for repo in ordered if (found := _ledger_row(repo))), None)
    if row:
        left["ledger"] = row
    if note:
        left["note"] = {
            "date": max(note.dates).isoformat(),
            "title": note.path.stem,
            "path": str(note.path),
        }

    begin = _begin(records, ordered, chat) or _gate(left)
    files = [f"Last run: {row}"] if row else []
    if begin and begin["source"] == "plan":
        files.append(f"Next step: {begin['text']}")
    sources.material[area.name] = {
        "commits": sorted(unique.values(), key=lambda c: (-c.stamp, c.sha)),
        "records": records,
        "notes": notes,
        "files": files,
    }

    return {
        "name": area.name,
        "kind": area.kind,
        "hub": area.hub,
        "status": status_of(dates, now, is_open),
        "last_event": max(dates).isoformat() if dates else None,
        "events": len(dates),
        "events_14d": sum(1 for d in dates if (now - d).days <= HOT_WINDOW),
        "summary": "",
        "left_off": left,
        "begin": begin,
        "warnings": warnings,
    }


def focus_view(
    sources: Sources, areas: list[Area], built: list[dict], focus: dict
) -> dict:
    """Both focus roles, each with its project's next step (the card's "Where to
    begin") and its open gate. `focus` is what docket focus holds now."""
    found = {}
    for role in ("primary", "secondary"):
        entry = dict(focus[role], next=None, gate=None)
        if name := entry["project"]:
            wanted = name.casefold()
            area = next(
                (
                    a
                    for a in areas
                    if wanted in (a.anchor.casefold(), a.name.casefold())
                ),
                None,
            )
            anchor = area.anchor if area else name
            gated = [
                r
                for r in sources.records
                if anchor and _links(r, anchor) and _open_gate(r)
            ]
            if idea := pick_idea(gated, None):
                gate = fm.get_field(idea.fields, "gate")
                entry["gate"] = {"id": idea.docket_id, "text": gate}
            if area:
                entry["next"] = next(
                    b["begin"] for b in built if b["name"] == area.name
                )
        found[role] = entry
    return found


ACTIVE = ("hot", "warm")  # statuses that get a card of their own
HERMES_PAPERS = 5


def _ref(record: Record) -> dict:
    return {
        "id": record.docket_id or record.path.stem,
        "title": record.title,
        "path": str(record.path),
    }


def project_cards(
    sources: Sources, areas: list[Area], built: list[dict]
) -> dict[str, dict]:
    """By area name, for the active areas: the last decision, the ideas still
    open and the unread papers of the records that link its anchor."""
    anchors = {a.name: a.anchor for a in areas}
    found = {}
    for area in built:
        if area["status"] not in ACTIVE:
            continue
        anchor = anchors[area["name"]]
        mine = [r for r in sources.records if anchor and _links(r, anchor)]
        decision = last_decision(mine)
        ideas = [
            r
            for r in mine
            if r.category == "Ideas"
            and r.status == "In Progress"
            and fm.get_field(r.fields, "verdict") in (None, "", "pending")
        ]
        unread = [r for r in mine if r.category == "Papers" and r.status == "Unread"]
        found[area["name"]] = {
            "decision": decision_line(decision, 160) if decision else None,
            "ideas": [_ref(r) for r in newest_first(ideas)],
            "papers": [_ref(r) for r in newest_first(unread)],
        }
    return found


def hermes_card(sources: Sources) -> dict:
    """Jobs handed to hermes and not finished, and the newest papers."""
    jobs = [
        r
        for r in open_items(sources.records, "Handoffs")
        if fm.get_field(r.fields, "to") == "hermes"
    ]
    papers = newest_first([r for r in sources.records if r.category == "Papers"])
    return {
        "jobs": [dict(_ref(r), status=r.status) for r in jobs],
        "papers": [dict(_ref(r), status=r.status) for r in papers[:HERMES_PAPERS]],
    }


def build(sources: Sources, areas: list[Area]) -> list[dict]:
    """Every area, hottest first, then most recently worked."""
    now = sources.now
    built = [build_area(area, sources, now) for area in areas]
    built.sort(key=lambda a: a["name"].lower())
    built.sort(key=lambda a: a["last_event"] or "", reverse=True)
    built.sort(key=lambda a: STATUSES.index(a["status"]))
    return built


# Zero-byte notes that name a category or a status, not a project.
_VOCABULARY = frozenset(
    [
        "chats", "completed", "done", "falsified", "findings", "focus", "gotchas",
        "handoffs", "ideas", "in progress", "open", "papers", "parked",
        "questions", "read", "retracted", "reviving", "runs", "skipped",
        "superseded", "taken", "threads", "unread",
    ]
)  # fmt: skip


def project_anchors(cfg: Config) -> list[str]:
    patterns = ignore_patterns(cfg.context)
    return sorted(
        path.stem
        for path in cfg.context.glob("*.md")
        if path.stat().st_size == 0
        and path.stem.lower() not in _VOCABULARY
        and not ignored(path, cfg.context, patterns)
    )


def find_repos(root: Path, depth: int = 3) -> list[Path]:
    """Git repositories under the projects root, looking inside plain folders."""
    found = []
    for path in sorted(root.iterdir()):
        if not path.is_dir() or path.name.startswith("."):
            continue
        if gitinfo.has_git(path):
            found.append(path)
        elif depth > 1:
            found += find_repos(path, depth - 1)
    return found


def draft_areas(cfg: Config) -> list[dict]:
    """One entry per project_id (checkouts of one project share it), then one per
    context anchor that no repo claims."""
    anchors = {name.lower(): name for name in project_anchors(cfg)}
    grouped: dict[str, list[str]] = {}
    for repo in find_repos(cfg.projects):
        grouped.setdefault(project_id(repo), []).append(
            repo.relative_to(cfg.projects).as_posix()
        )
    entries = []
    for pid, repos in grouped.items():
        entry: dict = {"name": pid, "kind": "research", "hub": "lab"}
        entry["repo"] = repos[0] if len(repos) == 1 else repos
        anchor = anchors.pop(pid.lower(), None)
        if anchor:
            entry["anchor"] = anchor
        entries.append(entry)
    entries += [
        {"name": name, "kind": "research", "hub": "lab", "anchor": name}
        for name in anchors.values()
    ]
    return entries
