"""Argument parsing and dispatch for the `docket` console entry point."""

from __future__ import annotations

import argparse
import sys

from docket import __version__
from docket.config import DocketError, load_config


def build_parser() -> argparse.ArgumentParser:
    # Local: every command module is imported lazily, and this is the only
    # thing the parser needs from one.
    from docket.commands.idea import KIND_CHOICES

    parser = argparse.ArgumentParser(
        prog="docket", description="A lab notebook your coding agent reads."
    )
    parser.add_argument("--version", action="version", version=f"docket {__version__}")
    parser.add_argument(
        "--config",
        help="path to config.toml (default: $DOCKET_CONFIG or ~/.docket/config.toml)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser(
        "capture", help="file a thought as a record and a Dashboard scratch bullet"
    )
    p.add_argument("text", nargs="+")
    p.add_argument("--project", metavar="ANCHOR", help="project anchor name")
    p.add_argument(
        "--unattended",
        action="store_true",
        help="record attended: false — for scheduled and autonomous writers",
    )
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("gotcha", help="record a gotcha note in the context vault")
    p.add_argument("--symptom", required=True)
    p.add_argument("--cause", required=True)
    p.add_argument("--fix", required=True)
    p.add_argument("--scope", required=True, help="comma-separated scope tags")
    p.add_argument("--project", required=True, help="project anchor name")
    p.add_argument("--note", help="free-text context appended as a body section")
    p.add_argument(
        "--unattended",
        action="store_true",
        help="record attended: false — for scheduled and autonomous writers",
    )
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser(
        "recall", help="search the context vault, and the personal vault read-only"
    )
    p.add_argument("query", nargs="?", help="a question, or words to match")
    p.add_argument("--full", metavar="ID", help="print one whole context record")
    p.add_argument("--all", action="store_true", help="bypass --k and the line cap")
    p.add_argument(
        "--lexical", action="store_true", help="stem search instead of semantic"
    )
    p.add_argument("--k", type=int, help="files per hub in a semantic recall")
    p.add_argument("--k-context", type=int, help="context records shown (default 5)")
    p.add_argument("--k-personal", type=int, help="personal notes shown (default 3)")
    p.add_argument("--json", action="store_true", help="print results as JSON")
    p.add_argument(
        "--hub",
        choices=("personal", "context", "both"),
        help="default: $DOCKET_RECALL_HUB, else both; --unattended: context",
    )
    p.add_argument(
        "--scope",
        choices=("all", "project", "isolated"),
        default="all",
        help="project: its records, all gotchas and findings, personal notes; "
        "isolated: its records only",
    )
    p.add_argument("--project", metavar="ANCHOR", help="project for --scope")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--attended", action="store_true", help="only records a human wrote")
    g.add_argument(
        "--unattended",
        action="store_true",
        help="only records written by a scheduled or autonomous process",
    )

    sub.add_parser(
        "index", help="embed new and changed notes for semantic recall (needs Ollama)"
    )

    p = sub.add_parser("idea", help="idea notes")
    idea_sub = p.add_subparsers(dest="idea_command", required=True)
    q = idea_sub.add_parser("import", help="one idea note per git branch")
    q.add_argument(
        "--repo", required=True, help="directory name under the projects root"
    )
    q.add_argument(
        "--unattended",
        action="store_true",
        help="record attended: false — for scheduled and autonomous writers",
    )
    q.add_argument("--dry-run", action="store_true")

    q = idea_sub.add_parser("new", help="file one idea against the branch it lives on")
    q.add_argument(
        "--branch", help="branch to seed from (default: the checked-out one)"
    )
    q.add_argument("--gate", help="the result that would refute this")
    q.add_argument("--decide-by", metavar="YYYY-MM-DD", help="date to decide by")
    q.add_argument("--parent", metavar="ID", help="docket_id this descends from")
    q.add_argument(
        "--inherits", metavar="G0001[,G0002]", help="finding ids this rests on"
    )
    q.add_argument(
        "--from-scratch",
        metavar="LINE",
        help="promote this line of the Dashboard.md scratch block",
    )
    q.add_argument("--kind", choices=KIND_CHOICES)
    q.add_argument(
        "--summary", help="2-3 sentences, written as the record's ## Summary"
    )
    q.add_argument(
        "--update",
        action="store_true",
        help="allow replacing the gate or summary the branch's record already has",
    )
    q.add_argument(
        "--unattended",
        action="store_true",
        help="record attended: false — for scheduled and autonomous writers",
    )
    q.add_argument("--dry-run", action="store_true")

    q = idea_sub.add_parser("show", help="one record with its links and backlinks")
    q.add_argument("id", help="any record id, not only an idea's")

    q = idea_sub.add_parser("verdict", help="record your verdict on an idea")
    q.add_argument("id")
    q.add_argument(
        "--verdict",
        required=True,
        help="pending, supports, refutes or inconclusive (supported = supports)",
    )
    q.add_argument(
        "--status",
        help="also set: Completed, Falsified, In Progress, Parked, Retracted, "
        "Reviving or Superseded",
    )
    q.add_argument("--note", help="why, appended to the record")
    q.add_argument(
        "--unattended",
        action="store_true",
        help="refused: only a person sets a verdict",
    )
    q.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("thread", help="working threads")
    thread_sub = p.add_subparsers(dest="thread_command", required=True)
    q = thread_sub.add_parser("new", help="start a thread note")
    q.add_argument("--project", required=True, help="project anchor name")
    q.add_argument("--title", required=True)
    q.add_argument("--scope", choices=("all", "project", "isolated"), default="all")
    q.add_argument(
        "--unattended",
        action="store_true",
        help="record attended: false — for scheduled and autonomous writers",
    )
    q.add_argument("--dry-run", action="store_true")

    q = thread_sub.add_parser("close", help="mark an open thread Done")
    q.add_argument("id")

    p = sub.add_parser("chat", help="chat summaries")
    chat_sub = p.add_subparsers(dest="chat_command", required=True)
    q = chat_sub.add_parser("save", help="file a chat summary")
    q.add_argument("--project", required=True, help="project anchor name")
    q.add_argument(
        "--file",
        required=True,
        help="markdown with ## Question, ## Notes used, ## Findings, "
        "## Decisions, ## Open questions",
    )
    q.add_argument("--thread", metavar="ID", help="thread this chat belongs to")
    q.add_argument("--harness", required=True)
    q.add_argument("--model", required=True)
    q.add_argument(
        "--unattended",
        action="store_true",
        help="record attended: false — for scheduled and autonomous writers",
    )
    q.add_argument("--dry-run", action="store_true")

    harnesses = ("local", "web", "cc", "hermes")
    unattended_help = "record attended: false — for scheduled and autonomous writers"

    p = sub.add_parser("handoff", help="work passed between harnesses")
    handoff_sub = p.add_subparsers(dest="handoff_command", required=True)
    q = handoff_sub.add_parser("new", help="file an open handoff")
    q.add_argument("--to", required=True, choices=harnesses)
    q.add_argument("--from", dest="sender", required=True, choices=harnesses)
    q.add_argument("--project", required=True, help="project anchor name")
    q.add_argument("--title", required=True)
    q.add_argument("--file", required=True, help="markdown body")
    q.add_argument("--origin", help="a record id or file name, or any other ref")
    q.add_argument("--harness", required=True)
    q.add_argument("--model", required=True)
    q.add_argument("--unattended", action="store_true", help=unattended_help)
    q.add_argument("--dry-run", action="store_true")
    q = handoff_sub.add_parser("take", help="claim an open handoff")
    q.add_argument("id")
    q.add_argument("--by", required=True, metavar="HARNESS/MODEL")
    q = handoff_sub.add_parser("done", help="close a taken handoff")
    q.add_argument("id")
    q.add_argument("--result", required=True, help="commit, chat id or handoff id")

    p = sub.add_parser("question", help="open questions")
    question_sub = p.add_subparsers(dest="question_command", required=True)
    q = question_sub.add_parser("new", help="file an open question")
    q.add_argument("--project", required=True, help="project anchor name")
    q.add_argument("--for", dest="audience", required=True, choices=("me", "claude"))
    q.add_argument("--text", required=True)
    q.add_argument("--unattended", action="store_true", help=unattended_help)
    q.add_argument("--dry-run", action="store_true")
    q = question_sub.add_parser("done", help="close an open question")
    q.add_argument("id")
    q.add_argument("--answer", required=True, help="a ref to the answer")

    p = sub.add_parser("inbox", help="open handoffs and questions for one harness")
    p.add_argument("--to", required=True, choices=harnesses)
    p.add_argument("--project", metavar="ANCHOR")
    p.add_argument("--json", action="store_true", help="print results as JSON")

    p = sub.add_parser(
        "guard",
        help="fail if the lines a push would add match the local denylist",
    )
    p.add_argument("tip", nargs="?", default="HEAD", help="scan up to this commit")
    p.add_argument("--since", metavar="SHA", help="what the remote ref holds now")
    p.add_argument(
        "--remote", metavar="NAME", help="skip only what this remote has (default: any)"
    )
    p.add_argument("--repo", default=".", help="default: the current directory")
    p.add_argument("--denylist", metavar="PATH", help="default: ~/.docket/denylist.txt")

    p = sub.add_parser("paper", help="papers to read")
    paper_sub = p.add_subparsers(dest="paper_command", required=True)
    q = paper_sub.add_parser("add", help="file an unread paper")
    q.add_argument("--url", required=True)
    q.add_argument("--title", required=True)
    q.add_argument("--project", required=True, help="project anchor name")
    q.add_argument("--idea", metavar="ID", help="an idea's docket_id")
    q.add_argument("--why", help="one line; recall searches it")
    q.add_argument("--harness")
    q.add_argument("--model")
    q.add_argument("--unattended", action="store_true", help=unattended_help)
    q.add_argument("--dry-run", action="store_true")
    q = paper_sub.add_parser("list", help="papers, newest first")
    q.add_argument("--project", metavar="ANCHOR")
    q.add_argument("--status", help="unread, read or skipped")
    q = paper_sub.add_parser("mark", help="mark a paper read or skipped")
    q.add_argument("id")
    q.add_argument("status", choices=("read", "skipped"))

    p = sub.add_parser("focus", help="the week's primary and secondary project")
    focus_sub = p.add_subparsers(dest="focus_command", required=True)
    q = focus_sub.add_parser("set", help="give a project a role")
    q.add_argument("project", help="project anchor or area name")
    q.add_argument("--role", required=True, choices=("primary", "secondary"))
    q.add_argument("--until", metavar="YYYY-MM-DD", help="last day of the role")
    q.add_argument("--reason", required=True)
    q.add_argument("--unattended", action="store_true", help=unattended_help)
    q.add_argument("--dry-run", action="store_true")
    q = focus_sub.add_parser("show", help="both roles as of today")
    q.add_argument("--json", action="store_true", help="print results as JSON")

    p = sub.add_parser("run", help="experiment runs")
    run_sub = p.add_subparsers(dest="run_command", required=True)
    q = run_sub.add_parser("record", help="append one metric row to the repo's ledger")
    q.add_argument("--run-id", required=True)
    q.add_argument("--idea", required=True, metavar="ID", help="an idea's docket_id")
    q.add_argument("--metric", required=True)
    q.add_argument("--value", required=True)
    q.add_argument("--note")
    q.add_argument("--project", help="repo name or path (default: the repo you are in)")
    q.add_argument("--unattended", action="store_true", help=unattended_help)
    q.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("dash", help="regenerate the focus block in Dashboard.md")
    p.add_argument("--md", action="store_true", help="write into Dashboard.md")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("list", help="list records in the context vault")
    p.add_argument("--category")
    p.add_argument("--status")
    p.add_argument("--project")
    p.add_argument(
        "--stubs",
        action="store_true",
        help=(
            "only records docket check warns about: unjudged (Completed, verdict "
            "pending) or no gate (In Progress); kind: scaffold is excluded"
        ),
    )
    g = p.add_mutually_exclusive_group()
    g.add_argument("--attended", action="store_true", help="only records a human wrote")
    g.add_argument(
        "--unattended",
        action="store_true",
        help="only records written by a scheduled or autonomous process",
    )

    sub.add_parser("check", help="validate the context vault (exit 1 on problems)")

    p = sub.add_parser("config", help="the live config against the template")
    config_sub = p.add_subparsers(dest="config_command", required=True)
    config_sub.add_parser(
        "check",
        help="report drift between ~/.docket/config.toml and the committed "
        "template; exit 1 on any drift",
    )

    p = sub.add_parser("init", help="wire a repo into docket; --check only reports")
    p.add_argument(
        "repo",
        nargs="?",
        help="directory under the projects root (default: the current directory; "
        "with --check and no repo, every registered repo)",
    )
    p.add_argument(
        "--namespace", help='branch pattern for [branches], e.g. "experiments/*"'
    )
    p.add_argument("--project-id", help="project_id for .docket.toml and the anchor")
    p.add_argument(
        "--check",
        action="store_true",
        help="report what is missing and write nothing; exit 1 if any repo is "
        "incomplete",
    )

    p = sub.add_parser(
        "identity", help="print the Device/Attended commit trailers for this machine"
    )
    p.add_argument(
        "--unattended",
        action="store_true",
        help="record attended: false — for scheduled and autonomous writers",
    )

    p = sub.add_parser(
        "brief", help="~200-token digest of one project or of all, from files"
    )
    g = p.add_mutually_exclusive_group()
    g.add_argument(
        "project",
        nargs="?",
        help="repo name under the projects root, or a path such as . (default: "
        "the repo you are in, else the hub brief)",
    )
    g.add_argument("--hub", action="store_true", help="digest across all projects")

    p = sub.add_parser(
        "state", help="where one project stands: idea, gate, decisions, commits"
    )
    p.add_argument("project", help="repo name under the projects root, or a path")
    p.add_argument("--json", action="store_true", help="print the fields as JSON")

    p = sub.add_parser(
        "hq", help="write HQ.html: the status of every area, from files only"
    )
    p.add_argument("--areas", metavar="PATH", help="areas file, over [hq] areas")
    p.add_argument(
        "--summaries",
        action="store_true",
        help="one line per hot or warm area: OpenRouter for lab, Ollama for "
        "personal and hobbies",
    )
    g = p.add_mutually_exclusive_group()
    g.add_argument("--json", action="store_true", help="print JSON, write nothing")
    g.add_argument(
        "--draft-areas",
        action="store_true",
        help="write an areas draft under <projects>/../hub for you to edit",
    )
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("todo", help="open to-dos; `todo add` appends one")
    p.add_argument("--area", help="only this area")
    p.add_argument("--max", type=int, metavar="MINUTES", help="effort at most this")
    p.add_argument("--due", dest="due_only", action="store_true", help="dated only")
    p.add_argument("--json", action="store_true", help="print results as JSON")
    todo_sub = p.add_subparsers(dest="todo_command")
    q = todo_sub.add_parser("add", help="append one line to the to-do file")
    q.add_argument("text")
    q.add_argument("--due", metavar="YYYY-MM-DD")
    q.add_argument("--open", action="store_true", help="no due date")
    q.add_argument("--tag", action="append", default=[], metavar="AREA")
    q.add_argument("--effort", help="15m, 1h, 1.5h")
    q.add_argument("--dry-run", action="store_true")
    return parser


def _attended(args: argparse.Namespace) -> bool | None:
    """The --attended/--unattended filter as a tri-state; None means no filter."""
    if getattr(args, "attended", False):
        return True
    return False if getattr(args, "unattended", False) else None


def dispatch(args: argparse.Namespace) -> int:
    if args.command == "guard":  # needs no config: it runs from a git hook
        from docket.commands.guard import run_guard

        text, code = run_guard(
            args.repo,
            args.tip,
            since=args.since,
            remote=args.remote,
            denylist=args.denylist,
        )
        print(text, file=sys.stderr if code else sys.stdout)
        return code
    cfg = load_config(args.config)
    if args.command == "todo":
        from docket.commands import todo

        filters = (args.area, args.max, args.due_only or None, args.json or None)
        if args.todo_command != "add":
            print(
                todo.run_todo_list(
                    cfg,
                    area=args.area,
                    max_minutes=args.max,
                    due_only=args.due_only,
                    as_json=args.json,
                )
            )
            return 0
        # a harness that allows `docket todo*` and asks for `docket todo add *`
        # must not be passed by `docket todo --json add`
        if any(value is not None for value in filters):
            raise DocketError("`docket todo add` takes no list filters before `add`")
        print(
            todo.run_todo_add(
                cfg,
                args.text,
                due=args.due,
                open_ended=args.open,
                tags=args.tag,
                effort=args.effort,
                dry_run=args.dry_run,
            )
        )
        return 0
    if args.command == "capture":
        from docket.commands.capture import run_capture

        print(
            run_capture(
                cfg,
                " ".join(args.text),
                project=args.project,
                unattended=args.unattended,
                dry_run=args.dry_run,
            )
        )
        return 0
    if args.command == "run":
        from docket.commands.run import run_run_record

        report, warning = run_run_record(
            cfg,
            run_id=args.run_id,
            idea=args.idea,
            metric=args.metric,
            value=args.value,
            note=args.note,
            project=args.project,
            unattended=args.unattended,
            dry_run=args.dry_run,
        )
        print(report)
        if warning:
            print(warning, file=sys.stderr)
        return 0
    if args.command == "gotcha":
        from docket.commands.gotcha import run_gotcha

        print(
            run_gotcha(
                cfg,
                symptom=args.symptom,
                cause=args.cause,
                fix=args.fix,
                scope=args.scope,
                project=args.project,
                note=args.note,
                unattended=args.unattended,
                dry_run=args.dry_run,
            )
        )
        return 0
    if args.command == "recall":
        from docket.commands.recall import run_recall

        print(
            run_recall(
                cfg,
                args.query,
                full=args.full,
                show_all=args.all,
                attended=_attended(args),
                lexical=args.lexical,
                k=args.k,
                k_context=args.k_context,
                k_personal=args.k_personal,
                as_json=args.json,
                hub=args.hub,
                scope=args.scope,
                project=args.project,
            )
        )
        return 0
    if args.command == "index":
        from docket.index import build_index

        print(build_index(cfg))
        return 0
    if args.command == "idea":
        if args.idea_command == "new":
            from docket.commands.idea import run_idea_new

            print(
                run_idea_new(
                    cfg,
                    branch=args.branch,
                    gate=args.gate,
                    decide_by=args.decide_by,
                    parent=args.parent,
                    inherits=args.inherits,
                    from_scratch=args.from_scratch,
                    kind=args.kind,
                    summary=args.summary,
                    update=args.update,
                    unattended=args.unattended,
                    dry_run=args.dry_run,
                )
            )
            return 0
        if args.idea_command == "show":
            from docket.commands.show import run_idea_show

            print(run_idea_show(cfg, args.id))
            return 0
        if args.idea_command == "verdict":
            from docket.commands.verdict import run_idea_verdict

            print(
                run_idea_verdict(
                    cfg,
                    args.id,
                    verdict=args.verdict,
                    status=args.status,
                    note=args.note,
                    unattended=args.unattended,
                    dry_run=args.dry_run,
                )
            )
            return 0
        from docket.commands.idea import run_idea_import

        print(
            run_idea_import(
                cfg, args.repo, unattended=args.unattended, dry_run=args.dry_run
            )
        )
        return 0
    if args.command == "thread":
        from docket.commands.thread import run_thread_close, run_thread_new

        if args.thread_command == "close":
            print(run_thread_close(cfg, args.id))
            return 0
        print(
            run_thread_new(
                cfg,
                project=args.project,
                title=args.title,
                scope=args.scope,
                unattended=args.unattended,
                dry_run=args.dry_run,
            )
        )
        return 0
    if args.command == "chat":
        from docket.commands.chat import run_chat_save

        print(
            run_chat_save(
                cfg,
                project=args.project,
                file=args.file,
                harness=args.harness,
                model=args.model,
                thread=args.thread,
                unattended=args.unattended,
                dry_run=args.dry_run,
            )
        )
        return 0
    if args.command == "handoff":
        from docket.commands import handoff

        if args.handoff_command == "take":
            print(handoff.run_handoff_take(cfg, args.id, by=args.by))
        elif args.handoff_command == "done":
            print(handoff.run_handoff_done(cfg, args.id, result=args.result))
        else:
            print(
                handoff.run_handoff_new(
                    cfg,
                    to=args.to,
                    sender=args.sender,
                    project=args.project,
                    title=args.title,
                    file=args.file,
                    harness=args.harness,
                    model=args.model,
                    origin=args.origin,
                    unattended=args.unattended,
                    dry_run=args.dry_run,
                )
            )
        return 0
    if args.command == "question":
        from docket.commands import question

        if args.question_command == "done":
            print(question.run_question_done(cfg, args.id, answer=args.answer))
        else:
            print(
                question.run_question_new(
                    cfg,
                    project=args.project,
                    audience=args.audience,
                    text=args.text,
                    unattended=args.unattended,
                    dry_run=args.dry_run,
                )
            )
        return 0
    if args.command == "inbox":
        from docket.commands.inbox import run_inbox

        print(run_inbox(cfg, to=args.to, project=args.project, as_json=args.json))
        return 0
    if args.command == "paper":
        from docket.commands import paper

        if args.paper_command == "list":
            print(paper.run_paper_list(cfg, project=args.project, status=args.status))
        elif args.paper_command == "mark":
            print(paper.run_paper_mark(cfg, args.id, args.status))
        else:
            print(
                paper.run_paper_add(
                    cfg,
                    url=args.url,
                    title=args.title,
                    project=args.project,
                    idea=args.idea,
                    why=args.why,
                    harness=args.harness,
                    model=args.model,
                    unattended=args.unattended,
                    dry_run=args.dry_run,
                )
            )
        return 0
    if args.command == "focus":
        from docket.commands import focus

        if args.focus_command == "show":
            print(focus.run_focus_show(cfg, as_json=args.json))
        else:
            print(
                focus.run_focus_set(
                    cfg,
                    args.project,
                    role=args.role,
                    reason=args.reason,
                    until=args.until,
                    unattended=args.unattended,
                    dry_run=args.dry_run,
                )
            )
        return 0
    if args.command == "dash":
        from docket.commands.dash import run_dash

        print(run_dash(cfg, md=args.md, dry_run=args.dry_run))
        return 0
    if args.command == "list":
        from docket.commands.listing import run_list

        print(
            run_list(
                cfg,
                category=args.category,
                status=args.status,
                project=args.project,
                stubs=args.stubs,
                attended=_attended(args),
            )
        )
        return 0
    if args.command == "identity":
        from docket.commands.identity import run_identity

        print(run_identity(cfg, unattended=args.unattended))
        return 0
    if args.command == "brief":
        from docket.commands.brief import current_repo, run_brief, run_hub_brief

        name = None if args.hub else args.project or current_repo(cfg)
        print(run_brief(cfg, name) if name else run_hub_brief(cfg))
        return 0
    if args.command == "state":
        from docket.commands.state import run_state

        print(run_state(cfg, args.project, as_json=args.json))
        return 0
    if args.command == "hq":
        from docket.commands.hq import run_hq

        print(
            run_hq(
                cfg,
                areas=args.areas,
                as_json=args.json,
                draft=args.draft_areas,
                summaries=args.summaries,
                dry_run=args.dry_run,
            )
        )
        return 0
    if args.command == "init":
        from docket.commands.init import run_init

        text, code = run_init(
            cfg,
            args.repo,
            check=args.check,
            namespace=args.namespace,
            project_id_override=args.project_id,
        )
        print(text)
        return code
    if args.command == "config":
        from docket.commands.config import run_config_check

        text, code = run_config_check(cfg)
        print(text)
        return code
    if args.command == "check":
        from docket.commands.check import run_check

        text, code = run_check(cfg)
        print(text)
        return code
    raise DocketError(f"unknown command {args.command}")  # pragma: no cover


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return dispatch(args)
    except DocketError as exc:
        print(f"docket: {exc}", file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
