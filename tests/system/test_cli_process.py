"""The real xlade program in a subprocess: banners, exit codes, and a whole session from init to clean."""

import os
import re
import shutil
import sys

import pytest

from tests.helpers import REPO_ROOT, SYSTEM_PATH, write_script
from xlade.cli.exitcodes import ExitCode


def lean_free(tool):
    """Skip a test that needs `tool` to be absent from the hermetic PATH."""
    if shutil.which(tool, path=SYSTEM_PATH):
        pytest.skip(f"{tool} is installed in {SYSTEM_PATH}")


@pytest.fixture
def session(cli, make_experiment, tmp_project, set_mode):
    """A project with one script experiment, ready for `xlade init`."""
    make_experiment("exp-x", entry="ok.sh", lean_toolchain="leanprover/lean4:v4.29.0")
    write_script(tmp_project / "ok.sh", "echo 'experiment ran'\n")
    return cli


# --- entry points -------------------------------------------------------------------------


def test_bare_command_prints_the_banner(cli):
    result = cli.run()
    assert result.returncode == 0
    assert "eXperimental Lean 4 advanced Development ecosystem" in result.stdout
    assert re.search(r"Version\s+v\d+\.\d+\.\d+", result.stdout)


def test_version_matches_the_one_in_the_banner(cli):
    version = cli.run("--version").stdout.strip()
    assert re.fullmatch(r"xLaDe v\d+\.\d+\.\d+", version)
    assert version.split()[1] in cli.run().stdout


def test_help_exits_zero_and_lists_the_commands(cli):
    result = cli.run("--help")
    assert result.returncode == 0
    for command in ["init", "mode", "list experiments", "list runs", "run", "rebuild", "doctor", "clean"]:
        assert command in result.stdout


def test_the_manual_launcher_in_bin_works(cli):
    result = cli.invoke([sys.executable, REPO_ROOT / "bin" / "xlade", "--version"], env={"PYTHONPATH": ""})
    assert result.returncode == 0
    assert result.stdout.startswith("  xLaDe v")


def test_the_installed_console_script_works(cli):
    script = os.path.join(os.path.dirname(sys.executable), "xlade")
    if not os.path.exists(script):
        pytest.skip("the xlade console script is not installed in this environment")
    result = cli.invoke([script, "--version"])
    assert result.returncode == 0
    assert result.stdout.startswith("  xLaDe v")


# --- exit codes ---------------------------------------------------------------------------


def test_unknown_command_exits_with_usage(cli):
    result = cli.run("frobnicate")
    assert result.returncode == ExitCode.USAGE
    assert "Unknown command: 'frobnicate'" in result.stdout


@pytest.mark.parametrize("arguments", [["mode"], ["run"], ["rebuild"], ["list"], ["mode", "bogus"]])
def test_missing_or_bad_arguments_exit_with_usage(cli, arguments):
    assert cli.run(*arguments).returncode == ExitCode.USAGE


def test_run_without_a_workspace_exits_with_environment(session):
    result = session.run("run", "exp-x")
    assert result.returncode == ExitCode.ENVIRONMENT
    assert "Workspace not initialised" in result.stdout


def test_failing_experiment_exits_with_failure(session, tmp_project):
    session.run("init")
    session.run("mode", "experimental")
    write_script(tmp_project / "ok.sh", "exit 1\n")

    result = session.run("run", "exp-x")

    assert result.returncode == ExitCode.FAILURE
    assert "Status: failed" in result.stdout


def test_experiment_refused_by_mode_exits_with_failure(session):
    session.run("init")
    session.run("mode", "stable")
    result = session.run("run", "exp-x")
    assert result.returncode == ExitCode.FAILURE
    assert "not allowed in mode: stable" in result.stdout


def test_broken_descriptor_exits_with_config(session, tmp_project):
    session.run("init")
    session.run("mode", "experimental")
    (tmp_project / "experiments" / "exp-x" / "experiment.toml").write_text("= =")
    assert session.run("run", "exp-x").returncode == ExitCode.CONFIG


def test_lean_policy_without_lake_exits_with_dependency(session, make_experiment):
    lean_free("lake")
    make_experiment("policy", type="lean-policy", entry="policy.lean")
    session.run("init")
    session.run("mode", "experimental")

    result = session.run("run", "policy")

    assert result.returncode == ExitCode.DEPENDENCY
    assert "lake not found" in result.stdout


def test_errors_never_show_a_traceback(session):
    for arguments in (["run", "x"], ["rebuild", "../etc"], ["mode", "x"], ["nonsense"]):
        assert "Traceback" not in session.run(*arguments).stderr


# --- a whole session ----------------------------------------------------------------------


def test_a_complete_session_from_init_to_clean(session, tmp_project, isolated_home, fake_bin):
    fake_bin.add("elan", "exit 0")
    fake_bin.add("lake", "exit 0")
    (tmp_project / "lean-toolchain").write_text("leanprover/lean4:v4.29.0\n")

    init = session.run("init")
    assert init.returncode == 0 and (tmp_project / ".xlade" / "experiments.lock").is_file()

    assert session.run("mode", "experimental").returncode == 0
    assert (isolated_home / ".xlade" / "mode").read_text() == "experimental\n"

    listing = session.run("list", "experiments")
    assert listing.returncode == 0 and "exp-x" in listing.stdout

    first = session.run("run", "exp-x")
    assert first.returncode == 0
    assert "experiment ran" in first.stdout and "Status: success" in first.stdout
    assert (tmp_project / ".xlade" / "last-run").read_text() == "exp-x\n"

    runs = session.run("list", "runs")
    assert runs.returncode == 0 and "exp-x" in runs.stdout and "success" in runs.stdout
    (run_id,) = re.findall(r"^\s*(\d{8}-\d{6}(?:-\d+)?)\s", runs.stdout, re.MULTILINE)

    doctor = session.run("doctor", path=fake_bin.path)
    assert doctor.returncode == 0 and "All checks passed." in doctor.stdout
    assert "(success: 1)" in doctor.stdout

    rebuild = session.run("rebuild", run_id, path=fake_bin.path)
    assert rebuild.returncode == 0, rebuild.stdout
    assert "Rebuilding run:" in rebuild.stdout and "Status: success" in rebuild.stdout
    assert fake_bin.calls("elan")[-1][1] == "toolchain install leanprover/lean4:v4.29.0"
    assert session.run("list", "runs").stdout.count("exp-x") == 2

    clean = session.run("clean")
    assert clean.returncode == 0
    assert not (tmp_project / ".xlade").exists() and not (isolated_home / ".xlade").exists()
    assert (tmp_project / "experiments" / "exp-x").is_dir()


def test_commands_work_from_a_subdirectory_of_the_workspace(session, tmp_project):
    session.run("init")
    session.run("mode", "experimental")
    deeper = tmp_project / "experiments" / "exp-x"

    result = session.run("run", "exp-x", cwd=deeper)

    assert result.returncode == 0
    assert f"Using workspace: {tmp_project}" in result.stdout
    assert not (deeper / ".xlade").exists()


def test_doctor_without_elan_exits_with_environment(session):
    lean_free("elan")
    result = session.run("doctor")
    assert result.returncode == ExitCode.ENVIRONMENT
    assert "elan-init.sh" in result.stdout


def test_rebuild_refuses_a_drifted_project_through_the_real_cli(session, tmp_project, fake_bin):
    fake_bin.add("elan", "exit 0")
    project = tmp_project / "experiments" / "exp-x" / "proj"
    project.mkdir()
    (project / "lean-toolchain").write_text("leanprover/lean4:v4.29.0\n")
    session.run("init")
    session.run("mode", "experimental")
    session.run("run", "exp-x")
    run_id = re.search(r"\d{8}-\d{6}(?:-\d+)?", session.run("list", "runs").stdout).group(0)
    (project / "lean-toolchain").write_text("leanprover/lean4:v4.32.2\n")

    result = session.run("rebuild", run_id, path=fake_bin.path)

    assert result.returncode == ExitCode.ENVIRONMENT
    assert "[drift]  toolchain:" in result.stdout
    assert fake_bin.calls("elan") == []
