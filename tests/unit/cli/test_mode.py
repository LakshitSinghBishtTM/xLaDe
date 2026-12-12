import pytest

from xlade.cli import mode
from xlade.cli.exitcodes import ExitCode


def mode_file(home):
    return home / ".xlade" / "mode"


@pytest.mark.parametrize("name", mode.VALID_MODES)
def test_valid_mode_is_saved_and_described(name, isolated_home, capsys):
    assert mode.run(name) is None

    assert mode_file(isolated_home).read_text() == f"{name}\n"
    out = capsys.readouterr().out
    assert f"Mode set: {name}" in out
    for feature in mode.MODE_FEATURES[name]:
        assert feature in out


def test_mode_overwrites_the_previous_one(isolated_home):
    mode.run("experimental")
    mode.run("stable")
    assert mode_file(isolated_home).read_text() == "stable\n"


def test_mode_keeps_other_global_state(isolated_home):
    (isolated_home / ".xlade").mkdir()
    (isolated_home / ".xlade" / "other").write_text("keep")

    mode.run("onboarding")

    assert (isolated_home / ".xlade" / "other").read_text() == "keep"


@pytest.mark.parametrize("name", ["", "unstable", "Experimental", "stable ", "--help"])
def test_invalid_mode_is_a_usage_error_and_saves_nothing(name, isolated_home, capsys):
    assert mode.run(name) == ExitCode.USAGE

    assert not (isolated_home / ".xlade").exists()
    out = capsys.readouterr().out
    assert "is not a valid mode" in out
    assert "stable, experimental, onboarding" in out


def test_invalid_mode_leaves_the_existing_one_alone(isolated_home):
    mode.run("experimental")
    mode.run("nonsense")
    assert mode_file(isolated_home).read_text() == "experimental\n"


def test_every_mode_has_a_description():
    assert set(mode.MODE_FEATURES) == set(mode.VALID_MODES)
    assert all(mode.MODE_FEATURES[name] for name in mode.VALID_MODES)
