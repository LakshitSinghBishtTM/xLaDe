"""`xlade run` end to end, in-process: real files, real bash scripts, fake lake where needed."""

import json

import pytest

from tests.helpers import write_script
from xlade.cli import run as run_cli
from xlade.cli.exitcodes import ExitCode
from xlade.cli.main import dispatch
from xlade.core import lean, runs


def history(project):
    return json.loads((project / ".xlade" / "metrics.json").read_text())


def last_run(project):
    return (project / ".xlade" / "last-run").read_text().strip()


def nothing_recorded(project):
    return not (project / ".xlade" / "metrics.json").exists() and not (project / ".xlade" / "runs").exists()


# --- refusing to run ----------------------------------------------------------------------


def test_run_needs_a_workspace(tmp_project, capsys):
    assert run_cli.run("exp-x") == ExitCode.ENVIRONMENT
    out = capsys.readouterr().out
    assert "Workspace not initialised" in out and "xlade init" in out
    assert not (tmp_project / ".xlade").exists()


def test_unknown_experiment_is_a_usage_error(workspace, capsys):
    assert run_cli.run("nope") == ExitCode.USAGE
    out = capsys.readouterr().out
    assert "Experiment not found: nope" in out and "xlade list experiments" in out
    assert nothing_recorded(workspace)


@pytest.mark.parametrize("exp_id", ["../outside", "..", ".", "", "exp-x/../exp-x", "exp-x/", "/etc"])
def test_an_experiment_id_that_is_a_path_is_refused_and_nothing_runs(exp_id, workspace, make_experiment, capsys):
    # A descriptor outside experiments/ must not be runnable through a crafted id.
    outside = workspace / "outside"
    outside.mkdir()
    (outside / "experiment.toml").write_text('type = "script-policy"\nentry = "ok.sh"\n')
    write_script(workspace / "ok.sh", "touch ran\n")

    assert run_cli.run(exp_id) == ExitCode.USAGE

    assert f"Experiment not found: {exp_id}" in capsys.readouterr().out
    assert not (workspace / "ran").exists()
    assert nothing_recorded(workspace)


def test_experiment_without_a_descriptor_is_a_config_error(workspace, capsys):
    (workspace / "experiments" / "bare").mkdir()
    assert run_cli.run("bare") == ExitCode.CONFIG
    assert "No experiment.toml found for bare" in capsys.readouterr().out
    assert nothing_recorded(workspace)


def test_unparsable_descriptor_is_a_config_error(workspace, capsys):
    (workspace / "experiments" / "exp-x" / "experiment.toml").write_text("this = = is not toml")
    assert run_cli.run("exp-x") == ExitCode.CONFIG
    assert "Failed to parse experiment.toml" in capsys.readouterr().out
    assert nothing_recorded(workspace)


# --- modes ---------------------------------------------------------------------------------


def test_experiment_not_allowed_in_the_current_mode_does_not_run(workspace, set_mode, capsys):
    set_mode("stable")
    write_script(workspace / "ok.sh", "touch ran\n")

    assert run_cli.run("exp-x") == ExitCode.FAILURE

    out = capsys.readouterr().out
    assert "not allowed in mode: stable" in out and "Allowed modes: experimental" in out
    assert not (workspace / "ran").exists()
    assert nothing_recorded(workspace)
    assert last_run(workspace) == "none"


def test_no_mode_set_counts_as_not_allowed(workspace, isolated_home, capsys):
    (isolated_home / ".xlade" / "mode").unlink()
    assert run_cli.run("exp-x") == ExitCode.FAILURE
    assert "not allowed in mode: unknown" in capsys.readouterr().out


@pytest.mark.parametrize("mode", ["experimental", "stable", "onboarding"])
def test_experiment_without_allowed_modes_runs_in_any_mode(mode, workspace, set_mode, make_experiment):
    make_experiment("anywhere", modes=None, entry="ok.sh")
    set_mode(mode)
    assert run_cli.run("anywhere") == ExitCode.OK


def test_experiment_allowed_in_several_modes(workspace, set_mode, make_experiment):
    make_experiment("both", modes=["stable", "experimental"], entry="ok.sh")
    set_mode("stable")
    assert run_cli.run("both") == ExitCode.OK


def test_the_header_shows_experiment_mode_and_declared_toolchain(workspace, make_experiment, capsys):
    make_experiment("tc", entry="ok.sh", lean_toolchain="leanprover/lean4:v4.29.0")
    run_cli.run("tc")
    out = capsys.readouterr().out
    assert "Running experiment:  tc" in out
    assert "Mode:                experimental" in out
    assert "Toolchain:           leanprover/lean4:v4.29.0" in out


def test_an_undeclared_toolchain_shows_as_unspecified(workspace, make_experiment, capsys):
    make_experiment("tc", entry="ok.sh", lean_toolchain=None)
    run_cli.run("tc")
    assert "Toolchain:           unspecified" in capsys.readouterr().out


# --- script-policy experiments ---------------------------------------------------------------


def test_a_passing_script_is_a_success(workspace, capsys):
    write_script(workspace / "ok.sh", "echo 'policy check passed'\nexit 0\n")

    assert run_cli.run("exp-x") == ExitCode.OK

    assert "Status: success" in capsys.readouterr().out


def test_script_output_is_shown_live(workspace, capfd):
    write_script(workspace / "ok.sh", "echo 'policy check passed'\n")
    run_cli.run("exp-x")
    assert "policy check passed" in capfd.readouterr().out


def test_a_failing_script_is_a_failure_with_its_own_exit_code_mapped(workspace, capsys):
    write_script(workspace / "ok.sh", "echo 'violation detected'\nexit 1\n")

    assert run_cli.run("exp-x") == ExitCode.FAILURE

    assert "Status: failed" in capsys.readouterr().out


def test_any_nonzero_script_exit_is_just_failed(workspace):
    write_script(workspace / "ok.sh", "exit 42\n")
    assert run_cli.run("exp-x") == ExitCode.FAILURE
    assert history(workspace)[0]["status"] == "failed"


def test_a_missing_entry_script_is_an_error(workspace, make_experiment, capsys):
    make_experiment("lost", entry="scripts/gone.sh")

    assert run_cli.run("lost") == ExitCode.CONFIG

    out = capsys.readouterr().out
    assert "Entry script not found: scripts/gone.sh" in out and "Status: error" in out
    assert history(workspace)[0]["status"] == "error"


def test_the_entry_is_relative_to_the_workspace_root_not_the_experiment(workspace, make_experiment):
    make_experiment("rooted", entry="scripts/where.sh")
    write_script(workspace / "scripts" / "where.sh", "pwd > where.txt\n")

    run_cli.run("rooted")

    assert (workspace / "where.txt").read_text().strip() == str(workspace)


def test_experiment_without_an_entry_is_simulated(workspace, make_experiment, capsys):
    make_experiment("dry", entry=None)

    assert run_cli.run("dry") == ExitCode.OK

    out = capsys.readouterr().out
    assert "simulated (no entry point defined)" in out and "Status: simulated" in out
    assert history(workspace)[0]["status"] == "simulated"


# --- lean-policy experiments ------------------------------------------------------------------


@pytest.fixture
def lean_policy(workspace, make_experiment):
    return make_experiment("policy", type="lean-policy", entry="policy.lean")


def test_lean_policy_runs_enforce_review_in_the_experiment(lean_policy, workspace, fake_bin, on_path, capsys):
    fake_bin.add("lake", "echo 'review ok'")
    on_path(fake_bin.path)

    assert run_cli.run("policy") == ExitCode.OK

    assert fake_bin.calls("lake") == [(str(lean_policy), "script run enforceReview")]
    out = capsys.readouterr().out
    assert "  review ok" in out and "Status: success" in out


def test_a_failing_lean_policy_shows_the_lake_output(lean_policy, workspace, fake_bin, on_path, capsys):
    fake_bin.add("lake", "echo 'proof not reviewed' >&2\nexit 1")
    on_path(fake_bin.path)

    assert run_cli.run("policy") == ExitCode.FAILURE

    out = capsys.readouterr().out
    assert "  proof not reviewed" in out and "Status: failed" in out


def test_lean_policy_without_lake_is_skipped_and_still_recorded(lean_policy, workspace, monkeypatch, capsys):
    monkeypatch.setattr(lean.shutil, "which", lambda name: None)

    assert run_cli.run("policy") == ExitCode.DEPENDENCY

    assert "lake not found" in capsys.readouterr().out
    assert history(workspace)[0]["status"] == "skipped"
    assert runs.load(runs.list_ids()[0])["status"] == "skipped"


# --- what a run leaves behind -----------------------------------------------------------------


def test_a_run_updates_last_run_even_when_it_fails(workspace):
    write_script(workspace / "ok.sh", "exit 1\n")
    run_cli.run("exp-x")
    assert last_run(workspace) == "exp-x"


def test_a_run_appends_to_the_history_and_makes_one_record(workspace):
    run_cli.run("exp-x")

    (entry,) = history(workspace)
    assert entry["experiment_id"] == "exp-x"
    assert entry["experiment_name"] == "Workspace Test"
    assert entry["mode"] == "experimental"
    assert entry["status"] == "success"
    assert entry["lean_toolchain"] == "leanprover/lean4:stable"
    assert entry["timestamp"]
    record = runs.load(entry["run_id"])
    assert record["experiment_id"] == "exp-x" and record["status"] == "success"


def test_every_run_gets_its_own_history_entry_and_record(workspace):
    for _ in range(3):
        run_cli.run("exp-x")

    entries = history(workspace)
    assert len(entries) == 3
    assert len({entry["run_id"] for entry in entries}) == 3
    assert runs.list_ids() == sorted(entry["run_id"] for entry in entries)


def test_runs_of_different_experiments_share_one_history(workspace, make_experiment):
    make_experiment("exp-y", entry="ok.sh")
    run_cli.run("exp-x")
    run_cli.run("exp-y")
    assert [entry["experiment_id"] for entry in history(workspace)] == ["exp-x", "exp-y"]
    assert last_run(workspace) == "exp-y"


def test_a_run_record_that_cannot_be_saved_does_not_lose_the_history(workspace, monkeypatch, capsys):
    def broken(record):
        raise OSError("disk full")

    monkeypatch.setattr(runs, "save", broken)

    assert run_cli.run("exp-x") == ExitCode.OK

    assert "Could not save run record" in capsys.readouterr().out
    assert history(workspace)[0]["run_id"] is None


def test_a_rebuilt_run_remembers_where_it_came_from(workspace):
    run_cli.run("exp-x", rebuilt_from="20260101-000000")
    assert runs.load(runs.list_ids()[0])["rebuilt_from"] == "20260101-000000"


def test_run_goes_through_the_dispatcher_too(workspace):
    assert dispatch(["run", "exp-x"]) == ExitCode.OK
    assert dispatch(["run"]) == ExitCode.USAGE
    assert dispatch(["run", "missing"]) == ExitCode.USAGE
    assert len(history(workspace)) == 1
