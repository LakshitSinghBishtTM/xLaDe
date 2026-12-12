import pytest

from xlade.cli import main
from xlade.cli.commands import COMMANDS
from xlade.cli.exitcodes import ExitCode


@pytest.fixture
def probe(monkeypatch):
    """Register a command named `probe` whose behaviour the test chooses."""

    def register(handler):
        monkeypatch.setitem(COMMANDS, "probe", handler)

    return register


# --- what the bare command and the flags print ---------------------------------------


def test_no_arguments_shows_the_banner(capsys):
    assert main.dispatch([]) == ExitCode.OK

    out = capsys.readouterr().out
    assert main.FULL_FORM in out
    assert main.MODEL in out
    assert f"v{main.VERSION}" in out
    assert main.LICENSE in out
    assert "xlade --help" in out


@pytest.mark.parametrize("flag", ["--version", "-v"])
def test_version_flag(flag, capsys):
    assert main.dispatch([flag]) == ExitCode.OK
    assert capsys.readouterr().out.strip() == f"xLaDe v{main.VERSION}"


@pytest.mark.parametrize("flag", ["--help", "-h"])
def test_help_flag(flag, capsys):
    assert main.dispatch([flag]) == ExitCode.OK
    out = capsys.readouterr().out
    assert "USAGE" in out and "COMMANDS" in out and "MODES" in out


def test_help_describes_every_command(capsys):
    main.print_help()
    out = capsys.readouterr().out
    for name in COMMANDS:
        assert f"\n    {name}" in out, f"--help does not list '{name}'"


def test_help_names_every_mode(capsys):
    from xlade.cli.mode import VALID_MODES

    main.print_help()
    out = capsys.readouterr().out
    for mode in VALID_MODES:
        assert f"\n    {mode} " in out


@pytest.mark.parametrize("flag", ["--help", "--version"])
def test_flags_after_a_command_are_not_special(flag, probe):
    seen = []
    probe(lambda args: seen.append(args) or ExitCode.OK)

    main.dispatch(["probe", flag])

    assert seen == [[flag]]


# --- routing ----------------------------------------------------------------------------


def test_unknown_command_is_a_usage_error(capsys):
    assert main.dispatch(["frobnicate"]) == ExitCode.USAGE

    out = capsys.readouterr().out
    assert "Unknown command: 'frobnicate'" in out
    assert "xlade --help" in out


def test_command_receives_the_remaining_arguments(probe):
    seen = []
    probe(lambda args: seen.append(args) or ExitCode.OK)

    assert main.dispatch(["probe", "a", "--b", "c"]) == ExitCode.OK
    assert seen == [["a", "--b", "c"]]


def test_command_exit_code_is_returned(probe):
    probe(lambda args: ExitCode.CONFIG)
    assert main.dispatch(["probe"]) == ExitCode.CONFIG


def test_easter_eggs_are_reachable(capsys):
    assert main.dispatch(["ai"]) == ExitCode.OK
    assert main.dispatch(["sudo", "ls"]) == ExitCode.USAGE
    assert "Unknown command: 'sudo'" in capsys.readouterr().out


# --- main(): turning outcomes into exit codes -----------------------------------------


def test_main_returns_a_plain_int(probe):
    probe(lambda args: ExitCode.FAILURE)
    code = main.main(["probe"])
    assert code == 1 and type(code) is int


def test_main_reads_sys_argv_by_default(monkeypatch, capsys):
    monkeypatch.setattr(main.sys, "argv", ["xlade", "--version"])
    assert main.main() == 0
    assert "xLaDe v" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("failure", "code", "shown"),
    [
        (PermissionError(13, "Permission denied", "/x"), ExitCode.PERMISSION, "Permission denied"),
        (FileNotFoundError(2, "No such file", "/y"), ExitCode.IO, "I/O error"),
        (OSError("disk full"), ExitCode.IO, "disk full"),
        (ValueError("bad value"), ExitCode.INTERNAL, "Unexpected error: ValueError: bad value"),
        (KeyError("k"), ExitCode.INTERNAL, "KeyError"),
    ],
)
def test_main_maps_errors_to_exit_codes_instead_of_a_traceback(failure, code, shown, probe, capsys):
    def explode(args):
        raise failure

    probe(explode)

    assert main.main(["probe"]) == code
    assert shown in capsys.readouterr().out


def test_permission_errors_come_with_a_hint(probe, capsys):
    def deny(args):
        raise PermissionError("nope")

    probe(deny)
    main.main(["probe"])
    assert "Check file permissions" in capsys.readouterr().out


def test_ctrl_c_exits_130_quietly(probe, capsys):
    def interrupt(args):
        raise KeyboardInterrupt

    probe(interrupt)

    assert main.main(["probe"]) == ExitCode.INTERRUPTED == 130
    assert "[cancelled]" in capsys.readouterr().out


def test_error_helper_formats_title_message_and_optional_hint(capsys):
    main.error("Title", "something broke")
    main.error("Title", "something broke", "try again")

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "  [error]  Title: something broke"
    assert lines[1] == "  [error]  Title: something broke"
    assert lines[2] == "           try again"
