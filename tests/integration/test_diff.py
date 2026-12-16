import pytest

from xlade.cli import diff
from xlade.cli.exitcodes import ExitCode
from xlade.cli.main import dispatch
from xlade.core import runs

FIRST = "20261209-031500"
SECOND = "20261210-080000"
HOST = {"system": "Linux", "machine": "x86_64", "libc": "glibc 2.39"}


def save(run_id, status="success", experiment="exp-x", mode="experimental", **environment):
    """Write a run record whose environment can be adjusted with keyword arguments."""
    runs.save(
        {
            "run_id": run_id,
            "experiment_id": experiment,
            "mode": mode,
            "timestamp": "2026-12-09 03:15:00",
            "status": status,
            "environment": {
                "toolchain": "leanprover/lean4:v4.29.0",
                "manifest": {"sha256": "aaa", "packages": [{"name": "mathlib", "rev": "a" * 40}]},
                "project_rev": "1" * 40,
                "host": HOST,
                "xlade_version": "2.1.0",
                **environment,
            },
        }
    )


def output(capsys):
    return capsys.readouterr().out


def test_two_runs_in_the_same_environment_say_so(initialized_project, capsys):
    save(FIRST)
    save(SECOND)

    assert diff.run(FIRST, SECOND) == ExitCode.OK

    out = output(capsys)
    assert f"A  {FIRST}  exp-x  success" in out and f"B  {SECOND}  exp-x  success" in out
    assert "[same]   Both runs used the same environment." in out
    assert "[diff]" not in out


def test_a_run_compared_with_itself_has_no_differences(initialized_project, capsys):
    save(FIRST)

    assert diff.run(FIRST, FIRST) == ExitCode.OK
    assert "[same]" in output(capsys)


def test_changed_toolchain_packages_and_revision_are_listed_with_the_runs_named(initialized_project, capsys):
    save(FIRST)
    save(
        SECOND,
        toolchain="leanprover/lean4:v4.32.2",
        manifest={"sha256": "bbb", "packages": [{"name": "mathlib", "rev": "c" * 40}]},
        project_rev="2" * 40,
    )

    diff.run(FIRST, SECOND)

    out = output(capsys)
    assert "[diff]   toolchain: run A leanprover/lean4:v4.29.0, run B leanprover/lean4:v4.32.2" in out
    assert "[diff]   package mathlib: aaaaaaaaaaaa -> cccccccccccc" in out
    assert "[diff]   project revision: 111111111111 -> 222222222222" in out
    assert "[same]" not in out


def test_a_different_outcome_in_the_same_environment_is_the_interesting_case(initialized_project, capsys):
    save(FIRST, status="success")
    save(SECOND, status="failed")

    diff.run(FIRST, SECOND)

    out = output(capsys)
    assert "[diff]   status: success -> failed" in out
    assert "[same]   Both runs used the same environment." in out


def test_the_experiment_mode_and_xlade_version_are_compared_too(initialized_project, capsys):
    save(FIRST)
    save(SECOND, experiment="exp-y", mode="stable", xlade_version="2.2.0")

    diff.run(FIRST, SECOND)

    out = output(capsys)
    assert "[diff]   experiment: exp-x -> exp-y" in out
    assert "[diff]   mode: experimental -> stable" in out
    assert "[diff]   xlade version: 2.1.0 -> 2.2.0" in out


def test_a_different_machine_is_shown_as_a_difference(initialized_project, capsys):
    save(FIRST)
    save(SECOND, host={**HOST, "machine": "aarch64"})

    diff.run(FIRST, SECOND)

    assert "[diff]   host machine: run A x86_64, run B aarch64" in output(capsys)


def test_runs_recorded_before_hosts_and_lakefiles_were_captured_still_compare(initialized_project, capsys):
    save(FIRST, host=None)
    save(SECOND, host=None)

    assert diff.run(FIRST, SECOND) == ExitCode.OK
    assert "[same]" in output(capsys)


def test_an_unknown_run_is_a_usage_error_that_changes_nothing(initialized_project, capsys):
    save(FIRST)

    assert diff.run(FIRST, SECOND) == ExitCode.USAGE

    assert f"Run not found: {SECOND}" in output(capsys)


@pytest.mark.parametrize("run_id", ["../../etc/passwd", "nonsense", ""])
def test_a_run_id_that_is_not_one_is_refused(run_id, initialized_project, capsys):
    save(FIRST)

    assert diff.run(FIRST, run_id) == ExitCode.USAGE
    assert "not a valid run id" in output(capsys)


def test_a_record_without_an_environment_cannot_be_compared(initialized_project, capsys):
    save(FIRST)
    runs.save({"run_id": SECOND, "experiment_id": "exp-x"})

    assert diff.run(FIRST, SECOND) == ExitCode.CONFIG
    assert f"Run record {SECOND} is incomplete" in output(capsys)


def test_a_workspace_is_needed(tmp_project, capsys):
    assert diff.run(FIRST, SECOND) == ExitCode.ENVIRONMENT
    assert "xlade init" in output(capsys)


def test_the_command_is_reachable_from_the_cli(initialized_project, capsys):
    save(FIRST)
    save(SECOND, status="failed")

    assert dispatch(["diff", FIRST, SECOND]) == ExitCode.OK
    assert "status: success -> failed" in output(capsys)
    assert dispatch(["diff", FIRST]) == ExitCode.USAGE
