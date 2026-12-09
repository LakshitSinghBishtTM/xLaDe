import json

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
        'id = "EXP-X"\nname = "History Test"\ntype = "script-policy"\n'
        'allowed_modes = ["experimental"]\nlean_toolchain = "leanprover/lean4:stable"\nentry = "ok.sh"\n'
    )
    (initialized_project / "ok.sh").write_text("exit 0\n")
    return initialized_project


def test_run_survives_a_corrupt_history_and_keeps_a_copy(workspace, capsys):
    (workspace / ".xlade" / "metrics.json").write_text("{broken")

    assert dispatch(["run", "exp-x"]) == ExitCode.OK

    copies = [p for p in (workspace / ".xlade").iterdir() if ".corrupt-" in p.name]
    assert [p.read_text() for p in copies] == ["{broken"]
    assert len(json.loads((workspace / ".xlade" / "metrics.json").read_text())) == 1
    assert "Saved as" in capsys.readouterr().out
    assert len(runs.list_ids()) == 1


def test_doctor_flags_a_history_that_is_not_a_run_list(workspace, capsys):
    (workspace / ".xlade" / "metrics.json").write_text('{"runs": []}')
    dispatch(["doctor"])
    assert "corrupted" in capsys.readouterr().out
