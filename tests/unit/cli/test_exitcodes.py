from xlade.cli.exitcodes import ExitCode


def test_codes_are_distinct_valid_process_exit_codes():
    values = [code.value for code in ExitCode]
    assert len(values) == len(set(values))
    assert all(0 <= value <= 255 for value in values)


def test_only_ok_is_zero():
    assert ExitCode.OK == 0
    assert all(code != 0 for code in ExitCode if code is not ExitCode.OK)


def test_shell_conventions_are_kept():
    assert ExitCode.NOT_EXECUTABLE == 126
    assert ExitCode.NOT_FOUND == 127
    assert ExitCode.INTERRUPTED == 130  # 128 + SIGINT
