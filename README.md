# docket

Research decision log CLI. Writes flat notes with MineHQ-shaped frontmatter into
the context vault and injects marker-delimited blocks into `Dashboard.md`.

    pip install -e .
    docket --help

Configuration lives in `~/.docket/config.toml` (override with `DOCKET_CONFIG`).
Every write is idempotent, confined to the three configured roots, and never
touches file content outside `<!-- docket:begin X -->` / `<!-- docket:end X -->`
markers.

Commands in v0: `init`, `capture`, `gotcha`, `recall`, `brief`, `state`, `idea new`,
`idea import`, `idea verdict`, `idea show`, `dash`, `list`, `check`, `identity`,
`config check`, `index`, `run record`, `thread new|close`, `chat save`, `handoff new|take|done`, `question new|done`,
`inbox`, `hq`, `guard`, `paper add|list|mark`, `focus set|show`.

## docket hq

    docket hq [--areas <path>] [--summaries] [--dry-run | --json]
    docket hq --draft-areas

Writes `HQ.html`, one self-contained read-only page showing every area you work
on: its status, where you left off and where to begin. It reads git, both vaults
and `areas.yaml`; it writes nothing in either vault, and the page loads nothing
from the network. It calls a model only with `--summaries`.

    [hq]
    areas    = "<personal>/areas.yaml"      # default
    schedule = "<personal>/schedule.yaml"   # default; optional, read only
    output   = "<projects>/../hub/HQ.html"  # default

`areas.yaml` is a list (or `areas:` list) of entries with `name`, `kind`
(`research`, `course`, `work`, `hobby`) and `hub` (`lab`, `personal`), plus any
of `repo` (name under the projects root, or a list), `anchor`, `notes` (globs in
`.docketignore` syntax, or `"#tag"` in quotes), `folders` (relative to the
directory holding the projects root) and `habit`. `--draft-areas` writes
`hub/areas.draft.yaml` from your repos and context anchors for you to edit, and
will not overwrite a draft you changed.

An area's events are:

- commits on any branch of its repos, except those with an `Attended: false`
  trailer and those that only did housekeeping (below). `folders` count the same
  way, by commits that touch them
- the `created` and `verdict_date` of records that link its anchor, papers
  excepted
- for each matching personal note, the dates of the commits that changed it, its
  `created`, `date` and `updated` fields (not future ones), and the modification
  date of an uncommitted edit.
  Autocommits count here because they are the only history of hand edits. A
  commit touching more than 20 files is an import or restructure and counts for
  nothing. Excluded notes (`docket: false`, `.docketignore`) never count

A commit whose changed files all match `[hq] ignore_paths` is housekeeping. It is
not an event, `docket state` does not list it and no summary prompt holds it. A
commit that also changes another file counts. A merge is judged by what it brought
in. Patterns use `.docketignore` syntax; `[]` counts every commit.

    [hq]
    ignore_paths = ["AGENTS.md", "CLAUDE.md", ".docket.toml", ".gitignore"]  # default

| status | rule |
|---|---|
| hot | last event at most 7 days ago and 3 or more events in 14 days |
| warm | last event 8 to 21 days ago, or within 7 days with 1 or 2 in 14 |
| stalled | last event 22 to 60 days ago with an open gate, handoff or question |
| cold | anything older, or 22 to 60 days with nothing open |

"Where to begin" is the first of: an open handoff to `local`, an open question
for you, the next unchecked `- [ ]` in `IMPLEMENTATION_PLAN.md`, the first open
question of the latest chat. With none of these it is the active idea's gate.

The page is a grid of cards that falls to one column below 700 px. It is HTML,
CSS and inline SVG, with no script.

- **Focus**: the two focus roles (`docket focus`), each with its next step by the
  rule above and its open gate. `--json` holds the same under `focus`.
- **Today**: habits due, unchecked PI actions, questions for you, open handoffs,
  and term and exam dates of the next 30 days
- **Timeline**: one week back to eight weeks ahead, one row per item of
  `timeline` (below), grouped by project. A bar runs from start to due. A filled
  diamond has no start. A hollow diamond was committed after its due date.
  Overdue items are orange. Items due before the window fold into one "N older
  overdue" row per project. Later and undated items fold into lists below.
- **One card per hot or warm area**: where to begin, last decision, open ideas,
  unread papers
- **Hermes**: handoffs to `hermes` not yet done, and the newest papers
- **Stalled and cold** areas, folded

A week is Monday to Sunday.

## docket todo

    docket todo [--area <name>] [--max <minutes>] [--due] [--json]
    docket todo add "<text>" (--due YYYY-MM-DD | --open) [--tag <Area>]...
                    [--effort 15m|1h] [--dry-run]

To-dos are the checkbox lines of `Todo.md` in the personal vault (`[hq] todo`)
and of personal notes with `kind: todo`:

    - [ ] Sort the sample shelf #Music-Prod ~1.5h
    - [ ] Book the room ~15m due:2027-01-20

`#Tag` names an area (spaces become hyphens), `due:` or `📅` sets a date and
`~15m` or `~1h` the effort. A line without a date is open-ended, and `- [x]` is
done. Notes under `Private/` or `Journal/` are never read. A to-do is planned work,
so neither file counts as activity of an area or as evidence of a habit.

The list is read-only: overdue first, then by date, then undated with the
shortest effort first. `--max` leaves out unknown efforts and `--due` leaves out
undated items. `docket check` warns on an invalid due date.

`todo add` is the only command that writes a to-do. It appends one line to the
to-do file, creating it if missing, and changes nothing else.

`docket hq` shows due items under Today, dated ones on the timeline and undated
ones in "Something to do". `--json` holds them as `todos`.

`--json` also holds `timeline`, one item per dated piece of open work: pending
`deadlines.yaml` entries, open or overdue gates with a `gate_date`, and focus
roles with an `--until`. Each has `id`, `title`, `kind` (`deadline`, `gate`,
`focus`), `type`, `course`, `project` (the first of `for`), `start`, `due`,
`start_source` and `overdue`.

A deadline entry may set `start` (YYYY-MM-DD), `type` (`deadline` (default),
`assignment`, `exam`, `meeting`, `other`) and `course` (free text). `docket
check` fails on a bad `date` or `start` and on an unknown `type`. The start of
an item is its `start` field (`start_source: field`), else the date of the first
context commit that added the entry or gate record (`git`), else nothing
(`none`). Entries are matched across commits by `venue`, so renaming one resets
its start. A focus item starts on the day the role was set.

`schedule.yaml` is optional:

    term:
      start: 2027-01-11
      exams: [{start: 2027-03-01, end: 2027-03-06}]
    habits:
      - area: Running        # an area name
        every: week          # week | month
        weeks: [1, 3]        # optional: weeks of the month
        day: saturday
        slot: morning        # free text
        done_when: note      # event | commit | record | note | {note: <pattern>}
    pi_meeting:
      actions_heading: Actions

A habit is done when the area has that kind of event in the week, or in the
month for a monthly habit with no `weeks`. A week that overlaps an exam range
pauses the habits of `hobby` areas. PI actions are the unchecked `- [ ]` items
under the actions heading of personal notes with `kind: pi-meeting`; a due date
is written `due 2027-01-20`, `[due:: 2027-01-20]` or `📅 2027-01-20`.

### Summaries

`--summaries` adds one line to each hot or warm area. Lines are cached in
`hq-cache.sqlite` beside the config file, keyed by a hash of their inputs, so an
unchanged area makes no model call. A plain `docket hq` shows the cached lines
that still match and calls nothing.

    [models]
    cloud = "openrouter/google/gemma-4-31b-it"  # default
    local = "ollama/gemma4:12b-mlx"             # default

    [privacy]
    personal   = "local"                        # default; or "cloud"
    local_only = ["Private/**", "Journal/**"]   # default

`[hq] lab_model` and `local_model`, when set, override these for lab and local
summaries. Cloud calls go to OpenRouter with the key in `OPENROUTER_API_KEY`.

| area | model | what the prompt may hold |
|---|---|---|
| hub `personal` or kind `hobby`, `personal = "local"` | local Ollama at `localhost:11434` only | commits, records, ledger, plan step, note excerpts |
| the same, `personal = "cloud"` | `[models] cloud` | the same, without `local_only` text and git logs of the personal vault |
| every other area | `[hq] lab_model`, else `[models] cloud` | context records, git logs outside the personal vault, and notes: with `share: cloud` under `"local"`, any note under `"cloud"` |

Two guards apply to every cloud prompt. Text of a personal note matching a
`local_only` glob never enters one, even with `share: cloud`. A secret scan
blocks the call if the prompt holds a key or token shape, a PEM block, an
assigned `password=`, `token=` or `api_key=`, or a long random-looking run. It
prints the area and the rule, never the text. Every request asks OpenRouter for
zero-data-retention endpoints (`"provider": {"zdr": true}`).

A context record that cites a personal note without `share: cloud` keeps its text
out of cloud prompts. Under `personal = "cloud"`, only a cited note that is
`local_only`, excluded or missing does this. It still counts as an event. A citation is a `personal:`
prefix or a personal-vault path in `origin`, `source` or `sources`, or a
`[[wikilink]]` anywhere in the record that names a personal note and no context
note. The same applies to a record that descends from such a record, followed
through `origin`, `source`, `sources`, `supersedes` and `parent` for up to 3
steps. A `context:` reference to a missing file also keeps the text local. A
quote pasted into a record with no citation is not detected.

`contrib/com.docket.hq.plist` is a template for an hourly LaunchAgent. Fill in
the `__DOCKET__` path and load it yourself. launchd does not inherit your shell
environment, so without the key in the installed copy only the local summaries
are made.

## docket guard

    docket guard [<tip>] [--since <sha>] [--remote <name>] [--repo <path>] [--denylist <path>]

Fails when the commits a push would publish hold a string from
`~/.docket/denylist.txt`: one plain string or regex per line, `#` for comments,
case ignored. It scans every commit that no remote has, not the net diff: added
lines, commit messages and file names. A finding names the commit, file and line,
never the matched text. Exit 1 means blocked; exit 2 means it could not scan, and
a missing denylist is one such case. It does not scan branch or tag names, tag
messages, or pull request text.

The denylist is local and must never be committed. Create it, then install the
hook in each repo you want guarded, from that repo's root:

    mkdir -p ~/.docket && touch ~/.docket/denylist.txt
    install -m 755 <docket>/contrib/pre-push "$(git rev-parse --git-path hooks)/pre-push"

The hook calls the `docket` on your `PATH`; set `DOCKET` to use another one.
`git push --no-verify` skips it.

## docket paper

    docket paper add --url <u> --title <t> --project <Anchor> [--idea <id>]
                     [--why "<one line>"] [--harness <h>] [--model <m>]
                     [--unattended] [--dry-run]
    docket paper list [--project <Anchor>] [--status unread|read|skipped]
    docket paper mark <P-id> read|skipped

`add` writes `paper-P<NNNN>-<slug>.md`, status `Unread`, with `--why` and the URL
as its body, so `recall` finds it after the next `docket index`. A paper is filed
once across all projects: a second `add` with the same URL, arXiv id or DOI exits
1 and writes nothing. The ids are read from the URL only, so an arXiv page and the
publisher's page of one paper count as two. `state` lists the three newest unread
papers of a project. A paper record is not an `hq` event.

## docket focus

    docket focus set <project> --role primary|secondary [--until YYYY-MM-DD]
                     --reason "<text>" [--unattended] [--dry-run]
    docket focus show [--json]

At most one project is primary and one secondary. A new primary moves the old one
to secondary, with its date, and the old secondary is parked. A new secondary
parks the old one. Parked here means only that it holds no role. `--until` is the
last day of the role; after it the role reads "choose next" until you `set` it. A
primary whose date has passed is parked and leaves the secondary in place.

`<project>` is a project anchor or an area name. The roles live in one record,
`focus-F<NNNN>-weekly-focus.md`, which gains a dated line with its reason at every
change. `show` and `hq` only read.

## docket run record

    docket run record --run-id <id> --idea <docket_id> --metric <name> --value <v>
        [--note "<text>"] [--project <name>] [--unattended]

Appends one metric row to the repo's ledger, the first of
`experiments/RESULTS.tsv`, `docs/RESULTS.tsv` and `RESULTS.tsv` that exists. With
none, it creates `experiments/RESULTS.tsv` with the columns `date`, `run_id`,
`idea_id`, `metric`, `value`, `note`, `commit`, `device`, `attended`. An existing
header is never changed: cells are placed by column name (`idea` counts as
`idea_id`), and a field with no column is named in a warning. An unknown idea id
is refused. It records evidence and never writes a verdict. It holds an exclusive
lock on the ledger while appending, so two runs at once both land.

## docket capture

    docket capture "<text>" [--project <Anchor>]

Files the thought as `capture-K<NNNN>-<slug>.md` in the context vault, and
appends a dated bullet to the Dashboard scratch block. On a machine with no
Dashboard it writes the record and warns.

## docket init

    docket init [--namespace <pattern>] [--project-id <id>] [<repo>]
    docket init --check [<repo>]

`init` wires one repo into docket. Every step is skipped when it is already
correct, so running it on a hand-wired repo is a no-op rather than a rewrite:

1. a git repo, a `.gitignore`, the 50 MB `.githooks/pre-commit` guard and
   `core.hooksPath`, and a private remote if there is none
2. the five largest files a push would carry, reported **before** any push.
   A file over 50 MB refuses the remote: GitHub blocks 100 MB outright and the
   fix afterwards is history surgery. This caught a 1.49 GiB `suite_report.html`
   once, and a 1.5 GiB `data/raw/Data.zip` since
3. `.docket.toml` carrying `project_id`
4. the research-log stanza in `AGENTS.md`, **appended**, never replacing what is
   there. The stanza is a template inside the package, so editing it once
   propagates to every repo wired afterwards
5. `CLAUDE.md`: absent becomes a symlink to `AGENTS.md`; a real file gets
   `@AGENTS.md` prepended; one that already imports is left alone
6. the `SessionStart` `docket brief` hook, merged into `.claude/settings.json`
   rather than overwriting it
7. the zero-byte type anchor in the context vault
8. `--namespace` adds a branch pattern to the global `[branches]` table,
   inserted before the `"*"` fallback so specific patterns still win
9. a verification pass: `docket brief` emits, `docket check` passes

`docket init --check [<repo>]` reports only. It writes nothing — no file, no git
mutation, no config edit — and prints one line per repo naming what is missing,
exiting 1 if any repo is incomplete, so it can go in a hook. With no repo
argument it checks every registered repo.

A directory that holds other repos rather than being one — QuadisPD holds the
app and its AWS infra — sets `container = true` in its `.docket.toml`. It is
still registered, so records can be filed against it, but `--check` gives it no
line at all and only counts it as skipped, and `init` refuses to wire it. An
expected condition reported on every run is noise. Branches that reach only the `"*"`
fallback are reported as a note rather than a gap, since a fallback branch is
drift in the namespace rather than missing wiring.

`docket brief <project>` prints a ~200-token digest of one repo, assembled
from files only: the first paragraph of `NORTH_STAR.md`, branch and unpushed
count, the active idea and its gate, the last three ledger rows from
`experiments/RESULTS.tsv`, falsified ideas, overlapping gotchas, and the
nearest deadline naming the project. Fields degrade one by one when a file
is missing, output is fitted to about 250 tokens, and nothing is written.
It is meant for a Claude Code `SessionStart` hook: `docket brief $(basename $PWD)`.
It adds a `Waiting:` line when the project has open handoffs or questions.

A project argument that is `.` or contains a path separator is a path against the
current directory: it must lie under the projects root and maps to the repo that
contains it. `init --check` follows the same rule. A nested repo named without a
path from the root, such as `brief group/repo`, therefore resolves only from the
projects root.

The brief also carries a `Last decision:` line: the newest of a verdict set on
an idea, or the first `## Decisions` bullet of the newest chat record. A verdict
without a `verdict_date` borrows the idea's own date, and the line says so.

`docket state <project>` answers "where is this project" in one call, within
3000 characters: standing claim, branch, the active idea with its gate, the
eight newest ideas, the last decision, open handoffs and questions, the five
newest attended commits, the three newest gotchas and pending deadlines. It
reads files and git only and writes nothing. `--json` prints the same fields
unclipped. The project argument resolves as it does for `brief`.

`docket brief --hub` prints a digest across all projects within the same budget:
open handoffs, open questions for you, overdue gates, and the newest three
findings or gotchas of the last 7 days. Plain `docket brief` prints the brief of
the repo you are in, and the hub brief outside any repo.

`docket recall "<question>"` searches the context vault and, read-only, the
personal vault. By default it is semantic: it ranks files by the exact cosine
between the question and their best chunk. It prints two lists with scores:
context records (`--k-context`, default 5), then personal notes (`--k-personal`,
default 3). Each hub is ranked on its own, so long notes cannot crowd out a
record on the same topic. `--k` sets both limits. It warns on stderr when the index is
stale. When Ollama or the vectors are unavailable it ranks by BM25 over the
index, and with no index at all it falls back to stem search. `[recall]
lexical_weight` (0 to 1) mixes BM25 ranks into the semantic ranking.
`--json` prints either mode as JSON, with a `context` and a `personal` list.

`--hub personal|context|both` picks the vaults. Without it, the
`DOCKET_RECALL_HUB` environment variable sets the default, so each agent harness
can choose its own; `--unattended` searches context only whatever it says.
`--scope project --project
<Anchor>` keeps that project's records, every project's gotchas and findings,
and personal notes. `--scope isolated` keeps that project's records only.

Two things keep a note out of the index and out of every `recall` search: a
`docket: false` line in the note, or a pattern in a `.docketignore` at the top
of either vault (globs, one per line; `dir/` matches a folder; no `!`). Run
`docket index` afterwards to purge what was already indexed. `recall --full
<id>` and `idea show <id>` still print an excluded record when asked for it
by id, with a line saying it is excluded. `list` and `brief` (project and hub)
leave it out.

`docket index` builds that index (`index.sqlite` beside the config file, the
one write outside the three roots). It embeds only new or changed chunks with
`[recall] embed_model` (default `embeddinggemma`, via a local Ollama). It skips
empty anchors, README, hidden directories, `Templates/`, `Attachments/`, files
over 300 KB and the private notes above.

`--lexical` runs the stem search. Terms are stemmed (aggregation matches aggregate) and every
note containing at least one term is a hit, ranked by how many terms it
contains. Results are tiered: every context record first, then personal
notes, each under its own header, because a record is a verdict and a note is
a mention. Records come back as frontmatter only (id, status, title, scope,
path), personal notes as the best-matching line plus one either side and
capped at five by default. Within a tier, up to five shown hits print in
full; more print one compact line each. Output is bounded at 60 rendered
lines, and any cut tier ends with a "N ..., showing M" line; `--all` lifts
both caps. `docket recall --full <id>` prints one record. `[recall.aliases]`
in config.toml maps a short form to its phrase (`sr = "successor
representation"`) and recall expands both ways on context records, so
either spelling finds a record that uses the other; personal notes match on
literal stems.

`docket check` triages ideas into two WARN classes, never a FAIL:
`<n> records unjudged — Completed, verdict still pending` (the branch merged,
nobody wrote a verdict) and `<n> records have no gate — In Progress, gate
empty` (nothing says what would falsify it). A record with `kind: scaffold`
in its frontmatter (phase, infra, repo-reset, env-setup work that lands code
but tests nothing) is in neither class. Parked and hand-set statuses are in
neither class either. `docket list --stubs` prints the two warned classes.
A third WARN, `<repo> — <id> is Completed but its branch <b> is checked out
with <n> paths uncommitted`, flags the case where `idea import` marked a
branch Completed because its tip sits inside main, which is also what a branch
that never received a commit looks like: the work may be sitting uncommitted
in the tree. Only the checked-out branch's record can fire, since repo-wide
dirt says nothing about a record whose branch is not checked out. Never a FAIL.

## Verdicts

    docket idea verdict <id> --verdict <value> [--status <Status>] [--note "<why>"]

The values are `pending`, `supports`, `refutes` and `inconclusive`
(`supported` is stored as `supports`). It writes `verdict` and `verdict_date`,
and appends a `**Verdict note.**` line for `--note`. Any verdict but `pending`
takes the record out of the unjudged and overdue-gate counts. Only a person sets
a verdict: the command refuses `--unattended` and a machine configured as
unattended. Records written by hand keep whatever verdict text they have.

## Links

    docket idea show <id>

It prints one record of any kind: its frontmatter, the records its `parent`,
`inherits`, `source`, `origin` and `chats` fields point to, and its backlinks,
grouped by kind. A backlink is any record with a field that names the id or the
file. Links written only in a body are not counted. It writes nothing.

## Threads and chats

    docket thread new --project <Anchor> --title <t> [--scope all|project|isolated]
    docket chat save --project <Anchor> --file <summary.md> [--thread <T-id>]
                     --harness <h> --model <m>
    docket thread close <T-id>

`thread new` writes `thread-T<NNNN>-<slug>.md`, whose body you then edit
freely. `thread close` moves it from `Open` to `Done`.

`chat save` writes `chat-C<NNNN>-<slug>.md` from a file holding exactly
`## Question`, `## Notes used`, `## Findings`, `## Decisions` and
`## Open questions`, in that order. The first line under `## Question` becomes
the title. With `--thread` it adds the chat id to the thread's `chats:` and the
harness to its `harnesses:`, and records
`origin: context:<file>@blob:<hash>`, which `git log --find-object=<hash>`
resolves to a commit. Both create any anchor they link to, and both reach `recall`
after `docket index`.

## Handoffs, questions and the inbox

    docket handoff new --to local|web|cc|hermes --from local|web|cc|hermes --project <Anchor>
                       --title <t> --file <body.md> [--origin <ref>]
                       --harness <h> --model <m>
    docket handoff take <H-id> --by <harness>/<model>
    docket handoff done <H-id> --result <commit, chat id or handoff id>
    docket question new --project <Anchor> --for me|claude --text <q>
    docket question done <Q-id> --answer <ref>
    docket inbox --to local|web|cc|hermes [--project <Anchor>] [--json]

A handoff moves `Open` -> `Taken` -> `Done`. `take` is the claim: take it before
you act, and if it exits 1, someone else has it. A refused move changes nothing.
`inbox` lists the open handoffs addressed to one harness, oldest first, then open
questions: those for Claude under `--to web`, those for you under `--to local`.

Known limits: the `take` lock holds on one machine only, so two machines can
both claim a handoff before their vaults sync. A blob `origin` leads to no commit
if the file is edited before the vault is committed.

## docket idea new

    docket idea new [--branch <b>] [--gate <text>] [--decide-by <date>]
                    [--parent <id>] [--inherits <G0004[,G0007]>]
                    [--from-scratch <line>] [--kind exploratory|scaffold]
                    [--summary <2-3 sentences>] [--update]

Files one idea against the branch it lives on, run from inside the repo. The
branch list is already a lab notebook — thirty-nine branches in four deliberate
namespaces on PathJEPA alone — so `idea new` reads it rather than asking you to
type it twice: **title, slug and namespace are seeded from the checked-out
branch** (`--branch` overrides), and the branch is matched against `[branches]`
the same way `idea import` matches it. A branch whose pattern says `gotcha` is
refused and pointed at `docket gotcha`; `main` is refused outright, because an
idea earns its own branch.

**It refuses to finish without a gate.** Either `--gate "<the result that would
refute this>"` for a hypothesis, or `--decide-by <YYYY-MM-DD>` for exploratory
work whose question is when to stop rather than what would falsify it. Nothing
is written on that path — no record, no dashboard edit. docket will not pick a
gate for you: a gate it invented is not one you committed to, and `docket check`
would wave it through on the day it was meant to bite. A re-run may leave both
flags off once the record already carries a gate, but an `idea import` stub,
whose gate is `""`, still has to supply one.

`--decide-by` writes `gate_date`, the same field the Blocking callout watches,
so an exploratory thread that quietly outlives its own deadline surfaces on the
dashboard exactly like an overdue hypothesis.

`--parent <id>` and `--inherits <G….>` are the forward links: an idea descends
from another idea, and rests on cross-project findings. Both are stored as bare
ids and are never given a stored backlink — Obsidian computes the inverse. An id
naming nothing in the vault is reported as a `note:` rather than refused, since
the parent may live in a project you have not imported yet.

`--kind scaffold` marks phase, infra and repo-setup work: it lands code but
tests no hypothesis, so `docket check` never counts it unjudged or gate-less.
`--kind exploratory` is its counterpart, the work that takes a date instead.

`--from-scratch "<line>"` promotes a thought out of the `Dashboard.md` scratch
block. It names the line by its exact text, or by any substring that matches
only one — two matches is an error listing both, because promoting the wrong
line edits a file you were not looking at. The line's text is pulled into the
record body as a dated quote, and the line itself is replaced in place with a
three-line stub naming the record, the branch, and the gate. If an open capture
record holds the same text, it is set to `Done` and its `promoted_to` field
links the idea:

```markdown
- 2026-09-03: try a nonlinear readout on frozen h_t → [[idea-pathjepa-0035-nonlinear-readout]]
  - promoted 2026-09-04 · pathjepa-0035 · experiments/nonlinear-readout
  - gate: a 2-layer MLP beats ridge-on-frame by >10% position MSE
```

Only the scratch block is read and only the scratch block is rewritten; every
other byte of `Dashboard.md` is returned untouched. Promoting twice rewrites
that stub rather than stacking a second one, and `docket dash`'s ` · Nd` ageing
suffix is stripped before the line is matched or rebuilt.

The record is written into the context vault with the frontmatter shape the
vault already uses, and **is idempotent by `docket_id`**: a second run finds the
record by its branch and edits it rather than adding one. Only the fields you
supplied that run move, and the device that first wrote a record keeps the
credit.

`--summary` writes a `## Summary` section, which gives `recall` more than the
title to match. Records are keyed by branch, so a second idea on one branch
reaches the first one's record. A re-run therefore refuses to replace a gate or
summary that is already there unless you pass `--update`, and never accepts a
record as its own `--parent`.

**`idea new` files an idea; it does not adjudicate one.** A new record is
`[[In Progress]]` because that is what filing one means, and on a re-run
`status`, `merged` and `last_commit` are left exactly as they are — so no
status, hand-set (`Falsified`, `Superseded`) or managed, is ever overwritten
here. Branch-derived state is `docket idea import`'s, which reads whole branch
histories; run it and a merged branch moves to `[[Completed]]` with the gate
intact. The split is not tidiness: `idea new` rides `git checkout -b`, so the
branch is typically seconds old with no commits of its own, which git cannot
tell apart from a fast-forward-merged one. Deriving status here would file every
new idea as already finished.

```yaml
categories: "[[Ideas]]"
type: "[[PathJEPA]]"
status: "[[In Progress]]"
docket_id: pathjepa-0035
title: Nonlinear readout
branch: experiments/nonlinear-readout
created: 2026-09-04
last_commit: 2026-09-03
merged: false
gate: "a 2-layer MLP beats ridge-on-frame by >10% position MSE"
gate_date: 2026-09-30
verdict: pending
parent: pathjepa-0034
inherits: [G0004]
device: mac
attended: true
```

`device` and `attended` come from `[identity]` — see below.


## Identity, attendance and commit trailers

```toml
[identity]
device   = "mac"      # a role: mac, cnslab, hermes
attended = true
```

**Every machine that writes to the vault needs its own `id_block`.** Ids are
numbered from the records a clone can see, so two clones that write without
pulling would otherwise give two records the same id. `id_block = k`, 0 to 9,
numbers this machine's records from `k*1000+1` to `k*1000+999`: with `mac` at 0
(the default) and `cnslab` at 1, they file `X0001` and `X1001`. Two machines
left on the same block can still collide; `docket check` reports that as a FAIL.

**`device` is a role, never a hostname.** A hostname stops being comparable the
moment the machine is replaced or renamed, and the question a record has to
answer two years later is which role wrote it — not what that laptop happened
to be called. `device` is required when the table exists; there is no default,
because falling back to the hostname would silently reintroduce the exact value
the role replaces. No `[identity]` table at all means neither field is written:
a machine that has not been told its role does not get to claim one.

`attended` says whether a human was at the keyboard. **`--unattended` writes
`attended: false`** and is accepted by every command that authors a record —
`gotcha`, `idea new`, `idea import` — and by `identity`. It always overrides
the config, so a scheduled writer can say so on a machine configured
`attended = true`, and nothing can claim attendance on a sweep's behalf. A
machine that is only ever driven by a scheduler sets `attended = false` as its
default instead. Until something could write `false`, the field carried no
information.

### Reading it back

`docket recall` and `docket list` take `--attended` / `--unattended`. **`recall`
marks unattended hits `UNATTENDED` in the hit line and adds a closing note**, so
an agent reading a result cannot miss that no human ever checked the work:

```
[context] demoproj-0001 · Ideas · DemoProj · status: In Progress · UNATTENDED
  Nightly sweep readout
note: 1 record marked UNATTENDED — written by a scheduled or autonomous
process. No human read the work behind them, so treat them as unreviewed.
```

An attendance filter drops the personal-vault tier entirely rather than
returning notes the filter never tested — attendance is a question only a
docket record can answer. A record written before the field existed carries no
`attended` at all, and matches neither filter: unknown is not the same as
unattended.

### Commit trailers

```
docket identity [--unattended]
```

prints the two trailers and nothing else:

```
Device: mac
Attended: false
```

docket does not commit; its two launchd agents do, and they pass `--unattended`
because launchd ran them and no human read the change. **Trailers, not
`user.name`** — authorship on GitHub stays the user's, while

```
git log --grep="Attended: false"
```

finds every commit no human stood behind. Pass them as the *last* `-m`: git
reads trailers only from the final paragraph, so a prose paragraph after them
silently invalidates the block. In a shell script build the arguments as an
array —

```bash
trailers=$(docket identity --unattended 2>/dev/null) || trailers=""
msg=(-m "log: auto $ts")
[ -n "$trailers" ] && msg+=(-m "$trailers")
git -C "$VAULT" commit -q "${msg[@]}"
```

— because `${trailers:+-m "$trailers"}` splits on the newline between the two
trailers and git then refuses the block. A failed or missing `docket` must
never stop the vault being committed, which is what the `|| trailers=""` is
for.


## docket config check

`~/.docket/config.toml` is the only file in the system that lives in neither a
repo nor a vault. Nothing carries it to a new machine and nothing notices when
it is lost — and most of it is portable. `src/docket/templates/config.template.toml`
is the committed half: copy it to `~/.docket/config.toml` on a new machine and
fill in every `<PLACEHOLDER>`.

```
docket config check
```

reports every place the live config and the template disagree, and **exits 1 on
any drift**, so it can gate a push. A branch pattern or a recall alias added
locally and never committed is exactly what a rebuild would silently drop:

```
DRIFT  branches  "spike/*" = "idea"  — live only, never committed; a rebuild would lose it
DRIFT  recall.aliases.som2 = "kohonen map"  — live only, never committed; a rebuild would lose it
DRIFT  dash.stale_days = 30  — live only, never committed; a rebuild would lose it
```

It reports the other directions too — in the template but missing locally, a
changed value, a whole new section — and **`[branches]` is compared in order**,
because the table is first-match-wins: the same patterns in a different
sequence are a different config, and a reorder that read as clean would be a
silent behaviour change.

**Machine-specific values are never compared**: the three roots, the dashboard
target, `identity.device`, `identity.attended` and `identity.id_block`. They differ legitimately on
every machine, and a report full of differences nobody can act on is a report
nobody reads. `device` and the paths carry `<PLACEHOLDER>` values in the
template, and a test fails if a real path or role is ever committed there.
`attended` is a boolean and cannot hold a placeholder, so it is committed as the
common value and excluded by name.

Comparison is on parsed TOML, not text, because the template is hand-maintained
and its comments are half its value. A commented-out block — `[dash]` is one —
is therefore never drift, and documents a knob without binding the machines to
it until someone uncomments it.


## Blocking callout

`docket dash` scopes to repos reachable from a `.docket.toml` (the directory
itself, else the nearest ancestor repo, else every repo nested beneath it, so a
directory holding several repos reports each) and lists at most `max_blocking`
entries in this severity order, with a `+N more` line pointing at
`docket check`, which reports the same set uncapped (as `WARN` lines that never
change its exit code). Idle repos are capped at `max_idle` the same way and
mirrored into `docket check` as `IDLE` lines.

1. `gate_date` passed, verdict still pending
2. commits unpushed for more than `unpushed_days`, or no remote configured
3. uncommitted paths whose oldest modification is older than `stale_days`
4. no git repository at all

Thresholds live in `~/.docket/config.toml`:

```toml
[dash]
unpushed_days = 3
stale_days = 7
max_blocking = 5
max_idle = 5
```
