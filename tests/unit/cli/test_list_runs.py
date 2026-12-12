from xlade.cli import list_runs
from xlade.cli.exitcodes import ExitCode
from xlade.core import runs


def save(run_id, experiment="exp-x", status="success", toolchain="leanprover/lean4:v4.29.0", rev=None, **extra):
    environment = {"toolchain": toolchain}
    if rev:
        environment["project_rev"] = rev
    runs.save({"run_id": run_id, "experiment_id": experiment, "status": status, "environment": environment, **extra})


def table_lines(capsys):
    return [line for line in capsys.readouterr().out.splitlines() if line.strip().startswith("20")]


def test_no_runs(tmp_project, capsys):
    assert list_runs.run() == ExitCode.OK
    out = capsys.readouterr().out
    assert "No runs recorded yet." in out
    assert "xlade run <experiment-id>" in out


def test_runs_are_listed_oldest_first_with_their_details(tmp_project, capsys):
    save("20261209-031500-2", experiment="exp-b", status="failed", toolchain="leanprover/lean4:v4.32.2")
    save("20261209-031500", experiment="exp-a")
    save("20261208-120000", experiment="exp-c")

    assert list_runs.run() == ExitCode.OK

    lines = table_lines(capsys)
    assert [line.split()[0] for line in lines] == ["20261208-120000", "20261209-031500", "20261209-031500-2"]
    assert lines[1].split()[1:] == ["exp-a", "success", "leanprover/lean4:v4.29.0"]
    assert lines[2].split()[1:] == ["exp-b", "failed", "leanprover/lean4:v4.32.2"]


def test_header_counts_runs_and_names_the_rebuild_command(tmp_project, capsys):
    save("20261209-031500")
    save("20261209-031501")

    list_runs.run()

    out = capsys.readouterr().out
    assert "Runs  (2 recorded)" in out
    assert "xlade rebuild <run-id>" in out


def test_project_revision_is_shortened_to_twelve_characters(tmp_project, capsys):
    save("20261209-031500", rev="0123456789abcdef0123456789abcdef01234567")
    list_runs.run()
    assert table_lines(capsys)[0].endswith("@ 0123456789ab")


def test_record_with_missing_fields_shows_unknown(tmp_project, capsys):
    runs.save({"run_id": "20261209-031500"})

    assert list_runs.run() == ExitCode.OK

    assert table_lines(capsys)[0].split()[1:] == ["unknown", "unknown", "unknown"]


def test_an_unreadable_record_does_not_hide_the_others(tmp_project, capsys):
    save("20261209-031500")
    (tmp_project / ".xlade" / "runs" / "20261209-031501.json").write_text("{broken")
    (tmp_project / ".xlade" / "runs" / "20261209-031502.json").write_text("[1, 2]")
    save("20261209-031503", experiment="exp-z")

    assert list_runs.run() == ExitCode.OK

    lines = table_lines(capsys)
    assert len(lines) == 4
    assert "unreadable" in lines[1] and "unreadable" in lines[2]
    assert "exp-z" in lines[3]


def test_files_that_are_not_run_ids_are_ignored(tmp_project, capsys):
    save("20261209-031500")
    (tmp_project / ".xlade" / "runs" / "notes.json").write_text("{}")

    list_runs.run()

    assert "Runs  (1 recorded)" in capsys.readouterr().out
