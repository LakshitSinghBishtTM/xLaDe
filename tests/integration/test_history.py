import json

from xlade.cli.exitcodes import ExitCode
from xlade.cli.main import dispatch
from xlade.core import runs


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
