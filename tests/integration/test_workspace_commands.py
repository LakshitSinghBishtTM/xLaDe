import json
import os

import pytest

from xlade.cli.exitcodes import ExitCode
from xlade.cli.main import dispatch
from xlade.core import runs


@pytest.fixture
def workspace(initialized_project, isolated_home):
    (isolated_home / ".xlade").mkdir()
    (isolated_home / ".xlade" / "mode").write_text("experimental\n")
    exp = initialized_project / "experiments" / "exp-x"
    exp.mkdir(parents=True)
    (exp / "experiment.toml").write_text(
        'id = "EXP-X"\nname = "Subdir Test"\ntype = "script-policy"\n'
        'allowed_modes = ["experimental"]\nlean_toolchain = "leanprover/lean4:stable"\nentry = "ok.sh"\n'
    )
    (initialized_project / "ok.sh").write_text("exit 0\n")
    return initialized_project


@pytest.fixture
def subdir(workspace, monkeypatch):
    deep = workspace / "experiments" / "exp-x" / "notes"
    deep.mkdir()
    monkeypatch.chdir(deep)
    return deep


def test_run_works_from_a_subdirectory(workspace, subdir):
    assert dispatch(["run", "exp-x"]) == ExitCode.OK

    assert os.getcwd() == str(workspace)
    assert len(runs.list_ids()) == 1
    assert json.loads((workspace / ".xlade" / "metrics.json").read_text())[0]["experiment_id"] == "exp-x"


def test_running_from_a_subdirectory_creates_no_state_there(workspace, subdir):
    dispatch(["run", "exp-x"])
    assert not (subdir / ".xlade").exists()


def test_list_commands_work_from_a_subdirectory(workspace, subdir, capsys):
    assert dispatch(["list", "experiments"]) == ExitCode.OK
    assert "exp-x" in capsys.readouterr().out


def test_doctor_sees_the_workspace_from_a_subdirectory(workspace, subdir, capsys):
    dispatch(["doctor"])
    out = capsys.readouterr().out
    assert "initialised" in out
    assert "not initialised" not in out


def test_commands_outside_any_workspace_still_report_it(tmp_project, isolated_home):
    assert dispatch(["run", "exp-x"]) == ExitCode.ENVIRONMENT
