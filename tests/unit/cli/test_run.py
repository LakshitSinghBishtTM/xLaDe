"""The building blocks of `xlade run`, with the lean wrappers faked. The whole command is in tests/integration."""

import json

import pytest

from xlade.cli import run
from xlade.cli.exitcodes import ExitCode
from xlade.core import lean, runs


@pytest.fixture
def lean_calls(monkeypatch):
    """Fake the lean wrappers. Set .result to change what they return; .calls records them."""

    class State:
        result = lean.LeanResult(success=True, returncode=0)
        calls = []
        envs = []

    state = State()
    state.calls = []
    state.envs = []

    def script(entry, cwd=None, passthrough=True, env=None):
        state.calls.append(("script", entry, cwd, passthrough))
        state.envs.append(env)
        return state.result

    def lake_script(name, cwd=None, passthrough=True):
        state.calls.append(("lake_script", name, cwd, passthrough))
        return state.result

    monkeypatch.setattr(lean, "run_script", script)
    monkeypatch.setattr(lean, "run_lake_script", lake_script)
    return state


# --- status and exit code ------------------------------------------------------------


def test_every_status_maps_to_an_exit_code():
    assert run.STATUS_EXIT_CODES == {
        "success": ExitCode.OK,
        "simulated": ExitCode.OK,
        "failed": ExitCode.FAILURE,
        "error": ExitCode.CONFIG,
        "skipped": ExitCode.DEPENDENCY,
    }


# --- script-policy ------------------------------------------------------------------


def test_script_policy_runs_the_entry_script_and_shows_its_output(tmp_project, lean_calls):
    (tmp_project / "check.sh").write_text("exit 0")

    assert run._execute("script-policy", "check.sh", "experiments/x") == "success"

    assert lean_calls.calls == [("script", "check.sh", None, True)]


def test_script_policy_tells_the_script_which_project_to_build_when_restored(tmp_project, lean_calls):
    (tmp_project / "check.sh").write_text("exit 0")

    run._execute("script-policy", "check.sh", "experiments/x", project_dir=".xlade/restores/20261209-031500")

    assert lean_calls.envs == [{"XLADE_PROJECT_DIR": str(tmp_project / ".xlade/restores/20261209-031500")}]


def test_script_policy_sets_no_project_dir_for_an_ordinary_run(tmp_project, lean_calls):
    (tmp_project / "check.sh").write_text("exit 0")

    run._execute("script-policy", "check.sh", "experiments/x")

    assert lean_calls.envs == [None]


def test_script_policy_reports_a_failing_script(tmp_project, lean_calls):
    (tmp_project / "check.sh").write_text("exit 1")
    lean_calls.result = lean.LeanResult(success=False, returncode=1)

    assert run._execute("script-policy", "check.sh", "experiments/x") == "failed"


def test_script_policy_with_a_missing_entry_is_an_error_and_runs_nothing(tmp_project, lean_calls, capsys):
    assert run._execute("script-policy", "scripts/gone.sh", "experiments/x") == "error"

    assert "Entry script not found: scripts/gone.sh" in capsys.readouterr().out
    assert lean_calls.calls == []


def test_a_directory_is_not_an_entry_script(tmp_project, lean_calls):
    (tmp_project / "scripts").mkdir()
    assert run._execute("script-policy", "scripts", "experiments/x") == "error"


# --- lean-policy --------------------------------------------------------------------


def test_lean_policy_runs_enforce_review_in_the_experiment_directory(lean_calls):
    assert run._execute("lean-policy", "policy.lean", "experiments/exp-001") == "success"

    assert lean_calls.calls == [("lake_script", "enforceReview", "experiments/exp-001", False)]


def test_lean_policy_failure_prints_the_lake_output_indented(lean_calls, capsys):
    lean_calls.result = lean.LeanResult(
        success=False, returncode=1, stdout="first line\n\n  second line\n", stderr="error: boom\n"
    )

    assert run._execute("lean-policy", "policy.lean", "experiments/x") == "failed"

    lines = capsys.readouterr().out.splitlines()
    assert lines == ["  first line", "    second line", "  error: boom"]


def test_lean_policy_without_lake_is_skipped_with_install_instructions(lean_calls, capsys):
    lean_calls.result = lean.LeanResult(success=False, returncode=-1, stderr="lake not found on PATH")

    assert run._execute("lean-policy", "policy.lean", "experiments/x") == "skipped"

    out = capsys.readouterr().out
    assert "lake not found" in out
    assert "elan-init.sh" in out


def test_a_lake_error_that_mentions_a_path_elsewhere_is_not_a_skip(lean_calls):
    lean_calls.result = lean.LeanResult(success=False, returncode=1, stderr="error: package not found at /x")
    assert run._execute("lean-policy", "policy.lean", "experiments/x") == "failed"


# --- experiments without anything to execute -------------------------------------------


@pytest.mark.parametrize(
    ("exp_type", "entry"),
    [
        ("script-policy", None),
        ("lean-policy", None),
        ("script-policy", ""),
        ("unknown", "something"),
        ("some-future-type", "entry"),
    ],
)
def test_experiments_without_a_runnable_entry_are_simulated(exp_type, entry, lean_calls, capsys):
    assert run._execute(exp_type, entry, "experiments/x") == "simulated"

    assert "simulated (no entry point defined)" in capsys.readouterr().out
    assert lean_calls.calls == []


# --- what gets recorded -----------------------------------------------------------------


def test_the_run_record_holds_what_rebuild_needs(initialized_project):
    snapshot = {"toolchain": "v4.29.0"}
    config = {"name": "My Experiment", "type": "script-policy"}

    run_id = run._write_record(
        "exp-x", "experimental", "2026-12-09 03:15:00", config, "success", snapshot, "20260101-000000"
    )

    record = runs.load(run_id)
    assert record["run_id"] == run_id
    assert record["experiment_id"] == "exp-x"
    assert record["experiment_name"] == "My Experiment"
    assert record["type"] == "script-policy"
    assert record["mode"] == "experimental"
    assert record["timestamp"] == "2026-12-09 03:15:00"
    assert record["status"] == "success"
    assert record["rebuilt_from"] == "20260101-000000"
    assert record["environment"] == snapshot


def test_a_descriptor_without_name_or_type_still_records(initialized_project):
    run_id = run._write_record("exp-x", "stable", "t", {}, "simulated", {}, None)

    record = runs.load(run_id)
    assert record["experiment_name"] == "exp-x"
    assert record["type"] == "unknown"
    assert record["rebuilt_from"] is None


def test_a_record_that_cannot_be_saved_warns_and_yields_no_id(initialized_project, monkeypatch, capsys):
    def broken(record):
        raise OSError("disk full")

    monkeypatch.setattr(runs, "save", broken)

    assert run._write_record("exp-x", "stable", "t", {}, "success", {}, None) is None

    out = capsys.readouterr().out
    assert "Could not save run record" in out and "disk full" in out


def test_the_metrics_entry_links_to_its_run_record(initialized_project):
    config = {"name": "My Experiment", "type": "lean-policy"}

    run._write_metrics("exp-x", "experimental", "v4.29.0", "2026-12-09 03:15:00", config, "failed", "20261209-031500")

    (entry,) = json.loads((initialized_project / ".xlade" / "metrics.json").read_text())
    assert entry == {
        "experiment_id": "exp-x",
        "experiment_name": "My Experiment",
        "type": "lean-policy",
        "mode": "experimental",
        "lean_toolchain": "v4.29.0",
        "timestamp": "2026-12-09 03:15:00",
        "status": "failed",
        "run_id": "20261209-031500",
    }


def test_metrics_are_written_even_without_a_run_record(initialized_project):
    run._write_metrics("exp-x", "stable", "unspecified", "t", {}, "success", None)
    (entry,) = metrics_entries(initialized_project)
    assert entry["run_id"] is None and entry["experiment_name"] == "exp-x"


def metrics_entries(project):
    return json.loads((project / ".xlade" / "metrics.json").read_text())
