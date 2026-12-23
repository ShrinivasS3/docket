from tests.conftest import snapshot
from tests.test_brief import _idea


def _record(cli, run_id, value, *extra, metric="gridness", idea="testproj-0003"):
    return cli("run", "record", "--run-id", run_id, "--idea", idea,
               "--metric", metric, "--value", value, *extra)  # fmt: skip


def _ledger(repo, rel="experiments/RESULTS.tsv"):
    return (repo.path / rel).read_text().splitlines()


def test_run_record_creates_ledger_and_appends_one_row(vault, here, cli):
    _idea(vault, 3, "Grid", status="In Progress")
    before = snapshot(vault.context)
    code, out, err = _record(cli, "r1", "0.31", "--note", "a\tb")
    assert (code, err) == (0, "") and out.startswith("recorded")
    head = here("rev-parse", "--short", "HEAD").strip()
    assert _ledger(here) == [
        "date\trun_id\tidea_id\tmetric\tvalue\tnote\tcommit\tdevice\tattended",
        f"2026-09-03\tr1\ttestproj-0003\tgridness\t0.31\ta b\t{head}\t\t",
    ]
    _record(cli, "r2", "0.32")
    assert len(_ledger(here)) == 3
    assert snapshot(vault.context) == before  # no verdict, no record touched


def test_run_record_refuses_unknown_idea(vault, here, cli):
    code, _, err = _record(cli, "r1", "1", idea="testproj-9999")
    assert code == 2 and "no record in Ideas" in err
    assert not (here.path / "experiments").exists()


def test_run_record_follows_an_existing_header(vault, repo, cli):
    _idea(vault, 3, "Grid")
    (repo.path / "docs").mkdir()
    header = "run_id\tmetric\tvalue\tidea\tverdict"
    (repo.path / "docs" / "RESULTS.tsv").write_text(f"# c\n{header}\nr0\tm\t1\tx\t")
    code, _, err = _record(
        cli, "r1", "2", "--note", "n", "--project", "TestProj", "--unattended"
    )
    assert code == 0 and "no column for date, note, commit, attended" in err
    assert _ledger(repo, "docs/RESULTS.tsv") == [
        "# c",
        header,
        "r0\tm\t1\tx\t",
        "r1\tgridness\t2\ttestproj-0003\t",
    ]
    assert not (repo.path / "experiments").exists()


def test_run_record_refuses_a_ledger_it_cannot_fill(vault, here, cli):
    _idea(vault, 3, "Grid")
    (here.path / "RESULTS.tsv").write_text("name\tscore\na\t1\n")
    code, _, err = _record(cli, "r1", "2")
    assert code == 2 and "no column for: run_id" in err
    assert _ledger(here, "RESULTS.tsv") == ["name\tscore", "a\t1"]


def test_brief_keeps_metric_and_value_of_long_run_ids(vault, here, cli):
    _idea(vault, 3, "Grid", status="In Progress")
    prefix = "synthetic-sweep-with-a-very-long-descriptive-name-"
    _record(cli, prefix + "a", "0.1111", metric="placeholder_score_low")
    _record(cli, prefix + "b", "0.2222", metric="placeholder_score_high")
    _, out, _ = cli("brief", ".")
    runs = next(line for line in out.splitlines() if line.startswith("Last 3 runs:"))
    assert "placeholder_score_low=0.1111" in runs
    assert "placeholder_score_high=0.2222" in runs
    assert "synthet…" in runs
    assert "metric=value" not in runs  # the header is not a run
