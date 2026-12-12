"""xlade.core.lean against a real process. bash is the only binary needed."""

import pytest

from tests.helpers import write_script
from xlade.core import lean


@pytest.fixture
def script(tmp_path):
    def make(body, name="run.sh"):
        return str(write_script(tmp_path / name, body, executable=False))

    return make


def test_capture_returns_what_the_script_printed(script):
    result = lean.run_script(script("echo out; echo err >&2"), passthrough=False)

    assert result.success
    assert result.stdout == "out\n"
    assert result.stderr == "err\n"


def test_failing_script_reports_its_exit_code(script):
    result = lean.run_script(script("echo nope; exit 7"), passthrough=False)

    assert not result
    assert result.returncode == 7
    assert result.stdout == "nope\n"


def test_passthrough_writes_to_the_terminal_and_not_to_the_result(script, capfd):
    result = lean.run_script(script("echo visible"), passthrough=True)

    assert result.success
    assert result.stdout == ""
    assert capfd.readouterr().out == "visible\n"


def test_script_runs_in_the_requested_directory(script, tmp_path):
    workdir = tmp_path / "elsewhere"
    workdir.mkdir()

    result = lean.run_script(script("pwd"), cwd=str(workdir), passthrough=False)

    assert result.stdout.strip() == str(workdir)


def test_entry_is_resolved_relative_to_cwd(tmp_path):
    workdir = tmp_path / "exp"
    write_script(workdir / "scripts" / "go.sh", "echo ran", executable=False)

    result = lean.run_script("scripts/go.sh", cwd=str(workdir), passthrough=False)

    assert result.stdout == "ran\n"


def test_script_does_not_need_the_executable_bit(tmp_path):
    # xlade starts scripts with `bash <entry>`, so a file mode of 644 is fine.
    path = write_script(tmp_path / "plain.sh", "exit 0", executable=False)
    assert not path.stat().st_mode & 0o111

    assert lean.run_script(str(path), passthrough=False)


def test_missing_script_fails_the_way_bash_does(tmp_path):
    result = lean.run_script(str(tmp_path / "missing.sh"), passthrough=False)

    assert not result
    assert result.returncode == 127
    assert "No such file" in result.stderr
