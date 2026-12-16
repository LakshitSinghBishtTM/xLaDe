"""xlade.core.lean with subprocess and PATH faked: what is run, how, and what comes back."""

import subprocess

import pytest

from xlade.core import lean


@pytest.fixture
def run_log(monkeypatch):
    """Fake subprocess.run. Records each call; set .completed to change what it returns."""

    class RunLog:
        calls = []
        completed = subprocess.CompletedProcess([], 0, stdout="out", stderr="err")
        raises = None

    log = RunLog()
    log.calls = []

    def fake_run(cmd, **kwargs):
        log.calls.append((cmd, kwargs))
        if log.raises is not None:
            raise log.raises
        return log.completed

    monkeypatch.setattr(lean.subprocess, "run", fake_run)
    return log


@pytest.fixture
def installed(monkeypatch):
    """Pretend every binary is on PATH."""
    monkeypatch.setattr(lean.shutil, "which", lambda name: f"/usr/bin/{name}")


@pytest.fixture
def nothing_installed(monkeypatch):
    monkeypatch.setattr(lean.shutil, "which", lambda name: None)


# (function, arguments, binary it needs, command it runs, passthrough by default)
WRAPPERS = [
    (lean.run_lake_script, ("enforceReview",), "lake", ["lake", "script", "run", "enforceReview"], True),
    (lean.run_lake_build, (), "lake", ["lake", "build"], True),
    (lean.run_lean_file, ("Main.lean",), "lean", ["lean", "Main.lean"], False),
    (lean.run_script, ("run.sh",), "bash", ["bash", "run.sh"], True),
    (lean.lean_version, (), "lean", ["lean", "--version"], False),
    (lean.lake_version, (), "lake", ["lake", "--version"], False),
    (lean.elan_toolchain_list, (), "elan", ["elan", "toolchain", "list"], False),
    (lean.elan_install_toolchain, ("leanprover/lean4:v4.29.0",), "elan", None, True),
]
IDS = [wrapper[0].__name__ for wrapper in WRAPPERS]


def test_result_is_truthy_exactly_when_it_succeeded():
    assert lean.LeanResult(success=True)
    assert not lean.LeanResult(success=False)


def test_result_defaults_describe_a_run_that_did_not_happen():
    result = lean.LeanResult(success=False)
    assert (result.returncode, result.stdout, result.stderr, result.command) == (-1, "", "", [])


def test_result_command_lists_are_not_shared_between_instances():
    first, second = lean.LeanResult(success=True), lean.LeanResult(success=True)
    first.command.append("x")
    assert second.command == []


@pytest.mark.parametrize(("function", "args", "binary", "command", "passthrough"), WRAPPERS, ids=IDS)
def test_missing_binary_is_a_failed_result_not_an_exception(
    function, args, binary, command, passthrough, nothing_installed, run_log
):
    result = function(*args)

    assert not result
    assert result.returncode == -1
    assert result.stderr == f"{binary} not found on PATH"
    assert result.command == [binary]
    assert run_log.calls == []


@pytest.mark.parametrize(("function", "args", "binary", "command", "passthrough"), WRAPPERS, ids=IDS)
def test_wrapper_runs_the_expected_command(function, args, binary, command, passthrough, installed, run_log):
    result = function(*args)

    (ran, _), *rest = run_log.calls
    assert rest == []
    assert result.command == ran
    if command is not None:
        assert ran == command
    else:
        assert ran == ["elan", "toolchain", "install", "leanprover/lean4:v4.29.0"]


@pytest.mark.parametrize(("function", "args", "binary", "command", "passthrough"), WRAPPERS, ids=IDS)
def test_wrapper_default_output_mode(function, args, binary, command, passthrough, installed, run_log):
    function(*args)

    _, kwargs = run_log.calls[0]
    assert ("capture_output" not in kwargs) is passthrough
    assert kwargs.get("text", None) is (None if passthrough else True)


def test_capture_mode_returns_everything_the_process_printed(installed, run_log):
    run_log.completed = subprocess.CompletedProcess([], 0, stdout="Lean (version 4.29.0)\n", stderr="warn\n")

    result = lean.lean_version()

    assert result.success
    assert (result.returncode, result.stdout, result.stderr) == (0, "Lean (version 4.29.0)\n", "warn\n")


def test_passthrough_streams_output_and_leaves_the_strings_empty(installed, run_log):
    result = lean.run_script("run.sh", passthrough=True)

    _, kwargs = run_log.calls[0]
    assert "capture_output" not in kwargs
    assert result.success and result.stdout == "" and result.stderr == ""


@pytest.mark.parametrize("passthrough", [True, False])
def test_nonzero_exit_is_a_failure_that_keeps_the_exit_code(passthrough, installed, run_log):
    run_log.completed = subprocess.CompletedProcess([], 3, stdout="", stderr="")

    result = lean.run_script("run.sh", passthrough=passthrough)

    assert not result
    assert result.returncode == 3


@pytest.mark.parametrize("passthrough", [True, False])
def test_env_is_added_to_the_environment_the_process_inherits(passthrough, installed, run_log, monkeypatch):
    monkeypatch.setenv("KEPT", "yes")

    lean.run_script("run.sh", passthrough=passthrough, env={"XLADE_PROJECT_DIR": "/restored"})

    _, kwargs = run_log.calls[0]
    assert kwargs["env"]["XLADE_PROJECT_DIR"] == "/restored"
    assert kwargs["env"]["KEPT"] == "yes"


@pytest.mark.parametrize("passthrough", [True, False])
def test_without_env_the_process_just_inherits_ours(passthrough, installed, run_log):
    lean.run_script("run.sh", passthrough=passthrough)

    _, kwargs = run_log.calls[0]
    assert kwargs["env"] is None


def test_cwd_is_passed_to_the_process(installed, run_log):
    lean.run_lake_script("x", cwd="experiments/exp-001")
    lean.run_lake_build(cwd="experiments/exp-002")
    lean.run_script("run.sh", cwd="experiments/exp-003")

    assert [kwargs["cwd"] for _, kwargs in run_log.calls] == [
        "experiments/exp-001",
        "experiments/exp-002",
        "experiments/exp-003",
    ]


def test_binary_vanishing_after_the_path_check_is_reported(installed, run_log):
    run_log.raises = FileNotFoundError()

    result = lean.run_lake_build()

    assert not result
    assert result.returncode == -1
    assert result.stderr == "Binary not found when executing: lake build"


def test_os_errors_become_failed_results(installed, run_log):
    run_log.raises = PermissionError(13, "Permission denied")

    result = lean.run_lean_file("Main.lean")

    assert not result
    assert result.returncode == -1
    assert result.stderr.startswith("OS error running lean Main.lean:")
    assert "Permission denied" in result.stderr
    assert result.command == ["lean", "Main.lean"]
