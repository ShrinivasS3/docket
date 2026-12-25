import json
import subprocess
import sys

from docket import fsio
from docket.commands.state import BUDGET_CHARS
from tests.conftest import days_ago, snapshot


def _idea(vault, num, title, *, created, status="Completed", verdict="pending",
          verdict_date=None, gate="", summary="", branch="", project="TestProj"):  # fmt: skip  # noqa: E501
    extra = f"verdict_date: {verdict_date}\n" if verdict_date else ""
    body = f"\n## Summary\n\n{summary}\n" if summary else ""
    (vault.context / f"idea-testproj-{num:04d}.md").write_text(
        f'---\ncategories: "[[Ideas]]"\ntype: "[[{project}]]"\n'
        f'status: "[[{status}]]"\ndocket_id: testproj-{num:04d}\ntitle: {title}\n'
        f'branch: {branch}\ncreated: {created}\ngate: "{gate}"\ngate_date: 2026-09-30\n'
        f"verdict: {verdict}\n{extra}---\n\n# {title}\n{body}"
    )


def _chat(vault, num, created, decisions):
    (vault.context / f"chat-C{num:04d}.md").write_text(
        f'---\ncategories: "[[Chats]]"\ntype: "[[TestProj]]"\ndocket_id: C{num:04d}\n'
        f"title: Chat {num}\ncreated: {created}\n---\n\n## Question\n\nq\n\n"
        f"## Decisions\n\n{decisions}\n\n## Open questions\n\n- none\n"
    )


def _populate(vault, repo):
    (repo.path / "NORTH_STAR.md").write_text("# N\n\nOne claim.\n")
    _idea(vault, 1, "Oldest", created="2026-08-01", status="Falsified",
          verdict="refutes", verdict_date="2026-08-20")  # fmt: skip
    _idea(vault, 2, "Active one", created="2026-08-05", status="In Progress",
          gate="accuracy above 0.9 on the held-out set", summary="Tries a thing.",
          branch="main")  # fmt: skip
    for num in range(3, 11):
        _idea(vault, num, f"Later {num}", created=f"2026-08-{num + 7:02d}")
    _idea(vault, 11, "Someone else", created="2026-09-01", project="OtherProj")
    _chat(vault, 1, "2026-08-10", "- Old choice")
    _chat(vault, 2, "2026-08-25", "- Keep the small model\n- Second bullet")
    (vault.context / "deadlines.yaml").write_text(
        "- venue: Workshop\n  date: 2026-09-13\n  for: [TestProj]\n"
    )
    repo.commit("human work", days_ago(2))
    (repo.path / "auto.txt").write_text("x")
    repo("add", "-A")
    repo("commit", "-q", "-m", "autosave\n\nAttended: false", date=days_ago(1))


def _state(cli):
    code, out, err = cli("state", "TestProj", "--json")
    assert code == 0, err
    return json.loads(out)


def test_state_fields_order_and_budget(vault, repo, cli):
    _populate(vault, repo)
    code, out, _ = cli("state", "TestProj")
    assert code == 0 and len(out.rstrip("\n")) <= BUDGET_CHARS
    heads = [
        "Standing claim: One claim.",
        "Branch: main",
        "Active idea: testproj-0002 — Active one",
        "Gate: accuracy above 0.9 on the held-out set",
        "Summary: Tries a thing.",
        "Ideas, newest first: (+2 more)",
        "Last decision: 2026-08-25 C0002 — Keep the small model",
        "Open handoffs: none",
        "Open questions: none",
        "Newest commits:",
        "Newest gotchas: none",
        "Deadlines:",
    ]
    at = [out.index(head) for head in heads]
    assert at == sorted(at)
    assert "autosave" not in out and "human work" in out
    assert "Someone else" not in out

    data = _state(cli)
    assert [i["id"][-4:] for i in data["ideas"]] == [
        f"{n:04d}" for n in range(10, 2, -1)
    ]
    assert data["active_idea"] == {
        "id": "testproj-0002",
        "status": "In Progress",
        "verdict": "pending",
        "date": "2026-08-05",
        "title": "Active one",
        "gate": "accuracy above 0.9 on the held-out set",
        "gate_date": "2026-09-30",
        "summary": "Tries a thing.",
    }
    assert data["last_decision"] == {
        "date": "2026-08-25",
        "id": "C0002",
        "kind": "chat",
        "text": "Keep the small model",
        "dated": True,
    }
    assert data["deadlines"] == [
        {"venue": "Workshop", "date": "2026-09-13", "days": 10}
    ]


def test_state_last_decision_is_the_newest_verdict(vault, repo, cli):
    _populate(vault, repo)
    _idea(vault, 12, "Judged", created="2026-08-02", status="Falsified",
          verdict="refutes", verdict_date="2026-09-01")  # fmt: skip
    assert _state(cli)["last_decision"]["id"] == "testproj-0012"
    _, out, _ = cli("brief", "TestProj")
    assert "Last decision:  2026-09-01 testproj-0012 — refutes: Judged" in out


def test_state_fits_budget_with_long_text(vault, repo, cli):
    _populate(vault, repo)
    for num in range(3, 11):
        _idea(vault, num, "Long title " * 30, created=f"2026-08-{num + 7:02d}")
    _idea(vault, 2, "Active one", created="2026-08-05", status="In Progress",
          gate="gate " * 100, summary="word " * 900, branch="main")  # fmt: skip
    code, out, _ = cli("state", "TestProj")
    assert code == 0 and len(out.rstrip("\n")) <= BUDGET_CHARS
    assert out.count("testproj-00") >= 9  # no idea is dropped to fit
    assert "Deadlines:" in out


def test_state_lists_waiting_and_gotchas(vault, repo, cli):
    body = vault.root / "body.md"
    body.write_text("do it\n")
    cli("handoff", "new", "--to", "cc", "--from", "web", "--project", "TestProj",
        "--title", "Pick this up", "--file", str(body), "--harness", "web",
        "--model", "m")  # fmt: skip
    cli("question", "new", "--project", "TestProj", "--for", "me", "--text", "Which?")
    for n in range(1, 5):
        cli("gotcha", "--symptom", f"Trap {n}", "--cause", "c", "--fix", "f",
            "--scope", "x", "--project", "TestProj")  # fmt: skip
    data = _state(cli)
    assert [h["id"] for h in data["handoffs"]] == ["H0001"]
    assert [q["id"] for q in data["questions"]] == ["Q0001"]
    assert [g["id"] for g in data["gotchas"]] == ["X0004", "X0003", "X0002"]
    assert data["active_idea"] is None and data["last_decision"] is None


def test_state_path_argument_and_no_writes(vault, repo, cli, monkeypatch):
    _populate(vault, repo)
    before = snapshot(*vault.roots)

    def refuse(*_a, **_k):
        raise AssertionError("state reached a write helper")

    monkeypatch.setattr(fsio, "write_text", refuse)
    _, by_name, _ = cli("state", "TestProj")
    monkeypatch.chdir(repo.path)
    assert cli("state", ".")[:2] == (0, by_name)
    assert snapshot(*vault.roots) == before


def test_state_does_not_wait_on_stdin(vault, repo):
    _populate(vault, repo)
    proc = subprocess.Popen(  # stdin stays open and is never written
        [sys.executable, "-m", "docket", "state", "TestProj"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
    )
    try:
        assert proc.wait(timeout=20) == 0
    finally:
        proc.kill()
        proc.stdin.close()
