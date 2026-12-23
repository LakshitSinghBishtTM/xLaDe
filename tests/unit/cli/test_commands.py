"""Argument handling in xlade.cli.commands, with the command modules replaced by recorders."""

import pytest

from xlade.cli import (
    audit,
    bisect,
    check,
    clean,
    commands,
    diff,
    doctor,
    export_run,
    fragility,
    import_run,
    init,
    list_experiments,
    list_runs,
    mode,
    rebuild,
    replay,
    run,
)
from xlade.cli.exitcodes import ExitCode
from xlade.core import workspace


@pytest.fixture
def entered(monkeypatch):
    """Count how often a command looks for the workspace root."""
    calls = []
    monkeypatch.setattr(workspace, "enter", lambda: calls.append("enter"))
    return calls


def stub(monkeypatch, module, result=None):
    """Replace module.run with a recorder returning result."""
    seen = []

    def fake(*args, **kwargs):
        seen.append((args, kwargs))
        return result

    monkeypatch.setattr(module, "run", fake)
    return seen


# --- exit codes ---------------------------------------------------------------------


def test_commands_that_return_nothing_succeed():
    assert commands._code(None) == ExitCode.OK


def test_commands_that_return_a_code_keep_it():
    assert commands._code(ExitCode.CONFIG) == ExitCode.CONFIG
    assert commands._code(5) == 5


def test_usage_prints_the_syntax_and_an_optional_tip(capsys):
    assert commands.usage("xlade thing <x>") == ExitCode.USAGE
    assert commands.usage("xlade thing <x>", tip="Try this.") == ExitCode.USAGE

    out = capsys.readouterr().out.splitlines()
    assert out[0] == "  Usage: xlade thing <x>"
    assert out[1] == "  Usage: xlade thing <x>"
    assert out[2] == "  Tip:   Try this."


# --- commands that need arguments ---------------------------------------------------


def test_mode_without_an_argument_is_a_usage_error(monkeypatch, capsys):
    seen = stub(monkeypatch, mode)
    assert commands.cmd_mode([]) == ExitCode.USAGE
    assert "xlade mode <stable|experimental|onboarding>" in capsys.readouterr().out
    assert seen == []


def test_mode_passes_only_the_first_argument(monkeypatch):
    seen = stub(monkeypatch, mode, ExitCode.OK)
    assert commands.cmd_mode(["stable", "extra"]) == ExitCode.OK
    assert seen == [(("stable",), {})]


def test_run_without_an_experiment_is_a_usage_error(monkeypatch, entered, capsys):
    seen = stub(monkeypatch, run)
    assert commands.cmd_run([]) == ExitCode.USAGE
    assert "xlade list experiments" in capsys.readouterr().out
    assert seen == [] and entered == []


def test_run_passes_the_experiment_id(monkeypatch, entered):
    seen = stub(monkeypatch, run, ExitCode.DEPENDENCY)
    assert commands.cmd_run(["exp-001", "ignored"]) == ExitCode.DEPENDENCY
    assert seen == [(("exp-001",), {})]


def test_run_with_audit_flag_enables_semantic_capsule(monkeypatch, entered):
    seen = stub(monkeypatch, run, ExitCode.OK)
    assert commands.cmd_run(["exp-001", "--audit"]) == ExitCode.OK
    assert seen == [(("exp-001",), {"with_audit": True})]


def test_list_without_a_target_is_a_usage_error(monkeypatch, entered, capsys):
    experiments = stub(monkeypatch, list_experiments)
    runs = stub(monkeypatch, list_runs)

    assert commands.cmd_list([]) == ExitCode.USAGE

    assert "xlade list <experiments|runs>" in capsys.readouterr().out
    assert experiments == [] and runs == [] and entered == []


def test_list_ignores_arguments_after_the_target(monkeypatch, entered):
    runs = stub(monkeypatch, list_runs, ExitCode.OK)
    assert commands.cmd_list(["runs", "extra"]) == ExitCode.OK
    assert len(runs) == 1


def test_list_dispatches_by_target(monkeypatch, entered):
    experiments = stub(monkeypatch, list_experiments, ExitCode.ENVIRONMENT)
    runs = stub(monkeypatch, list_runs, ExitCode.OK)

    assert commands.cmd_list(["experiments"]) == ExitCode.ENVIRONMENT
    assert commands.cmd_list(["runs"]) == ExitCode.OK
    assert len(experiments) == 1 and len(runs) == 1


def test_list_rejects_an_unknown_target(monkeypatch, entered, capsys):
    experiments = stub(monkeypatch, list_experiments)
    runs = stub(monkeypatch, list_runs)

    assert commands.cmd_list(["everything"]) == ExitCode.USAGE

    assert "Unknown list target: 'everything'" in capsys.readouterr().out
    assert experiments == [] and runs == []


# --- rebuild's flags ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["20261209-031500"], ("20261209-031500", False, False)),
        (["20261209-031500", "--force"], ("20261209-031500", True, False)),
        (["--force", "20261209-031500"], ("20261209-031500", True, False)),
        (["20261209-031500", "--restore"], ("20261209-031500", False, True)),
        (["--restore", "20261209-031500"], ("20261209-031500", False, True)),
    ],
)
def test_rebuild_reads_the_run_id_and_the_flags(args, expected, monkeypatch, entered):
    seen = stub(monkeypatch, rebuild, ExitCode.OK)

    assert commands.cmd_rebuild(args) == ExitCode.OK

    assert seen == [((expected[0],), {"force": expected[1], "restore": expected[2]})]


@pytest.mark.parametrize("args", [[], ["--force"], ["--restore"], ["a", "b"], ["a", "b", "--force"]])
def test_rebuild_needs_exactly_one_run_id(args, monkeypatch, entered, capsys):
    seen = stub(monkeypatch, rebuild)

    assert commands.cmd_rebuild(args) == ExitCode.USAGE

    assert "xlade rebuild <run-id> [--force | --restore]" in capsys.readouterr().out
    assert seen == [] and entered == []


# --- diff -----------------------------------------------------------------------------


@pytest.mark.parametrize("args", [[], ["20261209-031500"], ["a", "b", "c"]])
def test_diff_needs_exactly_two_run_ids(args, monkeypatch, entered, capsys):
    seen = stub(monkeypatch, diff)

    assert commands.cmd_diff(args) == ExitCode.USAGE

    assert "xlade diff <run-a> <run-b>" in capsys.readouterr().out
    assert seen == [] and entered == []


def test_diff_passes_both_run_ids_in_order(monkeypatch, entered):
    seen = stub(monkeypatch, diff, ExitCode.OK)

    assert commands.cmd_diff(["20261209-031500", "20261210-080000"]) == ExitCode.OK

    assert seen == [(("20261209-031500", "20261210-080000"), {})]


# --- check ----------------------------------------------------------------------------


@pytest.mark.parametrize("args", [[], ["exp-x"]])
def test_check_needs_an_experiment_and_at_least_one_toolchain(args, monkeypatch, entered, capsys):
    seen = stub(monkeypatch, check)

    assert commands.cmd_check(args) == ExitCode.USAGE

    assert "xlade check <experiment-id> <toolchain>..." in capsys.readouterr().out
    assert seen == [] and entered == []


def test_check_passes_the_experiment_and_every_toolchain(monkeypatch, entered):
    seen = stub(monkeypatch, check, ExitCode.FAILURE)

    assert commands.cmd_check(["exp-x", "v4.29.0", "v4.32.2"]) == ExitCode.FAILURE

    assert seen == [(("exp-x", ["v4.29.0", "v4.32.2"]), {})]


# --- export and import ----------------------------------------------------------------


@pytest.mark.parametrize("args", [[], ["a", "b", "c"]])
def test_export_takes_a_run_id_and_an_optional_file(args, monkeypatch, entered, capsys):
    seen = stub(monkeypatch, export_run)

    assert commands.cmd_export(args) == ExitCode.USAGE

    assert "xlade export <run-id> [file]" in capsys.readouterr().out
    assert seen == [] and entered == []


def test_export_makes_the_file_name_absolute_before_the_workspace_is_entered(monkeypatch, tmp_path, entered):
    monkeypatch.chdir(tmp_path)
    seen = stub(monkeypatch, export_run, ExitCode.OK)

    assert commands.cmd_export(["20261209-031500", "out.tar"]) == ExitCode.OK
    assert commands.cmd_export(["20261209-031500"]) == ExitCode.OK
    assert commands.cmd_export(["20261209-031500", "cap.tar", "--capsule"]) == ExitCode.OK
    assert commands.cmd_export(["20261209-031500", "full.tar", "--capsule", "--terms"]) == ExitCode.OK

    assert seen == [
        (("20261209-031500", str(tmp_path / "out.tar")), {}),
        (("20261209-031500", None), {}),
        (("20261209-031500", str(tmp_path / "cap.tar")), {"include_capsule": True}),
        (("20261209-031500", str(tmp_path / "full.tar")), {"include_capsule": True, "include_terms": True}),
    ]


@pytest.mark.parametrize("args", [[], ["a", "b"]])
def test_import_takes_exactly_one_file(args, monkeypatch, entered, capsys):
    seen = stub(monkeypatch, import_run)

    assert commands.cmd_import(args) == ExitCode.USAGE

    assert "xlade import <file>" in capsys.readouterr().out
    assert seen == [] and entered == []


def test_import_makes_the_file_name_absolute_before_the_workspace_is_entered(monkeypatch, tmp_path, entered):
    monkeypatch.chdir(tmp_path)
    seen = stub(monkeypatch, import_run, ExitCode.OK)

    assert commands.cmd_import(["run.tar"]) == ExitCode.OK

    assert seen == [((str(tmp_path / "run.tar"),), {})]


# --- which commands look for the workspace root --------------------------------------


@pytest.mark.parametrize(
    ("handler", "module", "args"),
    [
        (commands.cmd_run, run, ["exp"]),
        (commands.cmd_rebuild, rebuild, ["20261209-031500"]),
        (commands.cmd_diff, diff, ["20261209-031500", "20261210-080000"]),
        (commands.cmd_check, check, ["exp-x", "v4.29.0"]),
        (commands.cmd_audit, audit, ["exp-x"]),
        (commands.cmd_bisect, bisect, ["exp-x", "v4.29.0", "v4.34.0"]),
        (commands.cmd_fragility, fragility, ["exp-x"]),
        (commands.cmd_replay, replay, ["exp-x"]),
        (commands.cmd_export, export_run, ["20261209-031500"]),
        (commands.cmd_import, import_run, ["run.tar"]),
        (commands.cmd_doctor, doctor, []),
        (commands.cmd_list, list_runs, ["runs"]),
        (commands.cmd_list, list_experiments, ["experiments"]),
    ],
)
def test_these_commands_work_from_a_subdirectory(handler, module, args, monkeypatch, entered):
    stub(monkeypatch, module)
    handler(args)
    assert entered == ["enter"]


@pytest.mark.parametrize(("handler", "module"), [(commands.cmd_init, init), (commands.cmd_clean, clean)])
def test_init_and_clean_only_act_on_the_current_directory(handler, module, monkeypatch, entered):
    # Walking up to a parent workspace here could initialise or delete the wrong one.
    seen = stub(monkeypatch, module)
    assert handler([]) == ExitCode.OK
    assert len(seen) == 1
    assert entered == []


def test_doctor_result_is_returned(monkeypatch, entered):
    stub(monkeypatch, doctor, ExitCode.ENVIRONMENT)
    assert commands.cmd_doctor([]) == ExitCode.ENVIRONMENT


# --- registry and easter eggs ---------------------------------------------------------


def test_audit_bisect_and_fragility_parse_flags(monkeypatch, entered):
    seen_audit = stub(monkeypatch, audit, ExitCode.OK)
    assert commands.cmd_audit(["exp-x", "--fresh", "--toolchain", "v4.29.0", "--json"]) == ExitCode.OK
    assert seen_audit == [(("exp-x",), {"fresh": True, "toolchain": "v4.29.0", "as_json": True})]
    assert commands.cmd_audit([]) == ExitCode.USAGE
    assert commands.cmd_audit(["exp-x", "--toolchain"]) == ExitCode.USAGE

    seen_bisect = stub(monkeypatch, bisect, ExitCode.OK)
    assert commands.cmd_bisect(["exp-x", "v4.29.0", "v4.34.0", "--no-shim", "--json"]) == ExitCode.OK
    assert seen_bisect == [(("exp-x", ["v4.29.0", "v4.34.0"]), {"try_shims": False, "as_json": True})]
    assert commands.cmd_bisect(["exp-x", "v4.29.0"]) == ExitCode.USAGE

    seen_frag = stub(monkeypatch, fragility, ExitCode.OK)
    assert commands.cmd_fragility(["exp-x", "--static-only", "--toolchain", "v4.35.0", "--json"]) == ExitCode.OK
    assert seen_frag == [(("exp-x",), {"static_only": True, "toolchain": "v4.35.0", "as_json": True})]
    assert commands.cmd_fragility([]) == ExitCode.USAGE
    assert commands.cmd_fragility(["exp-x", "--toolchain"]) == ExitCode.USAGE

    seen_replay = stub(monkeypatch, replay, ExitCode.OK)
    assert (
        commands.cmd_replay(
            ["exp-x", "--from", "v4.29.0", "--to", "v4.35.0", "--mode", "overlay", "--external", "--json"]
        )
        == ExitCode.OK
    )
    assert seen_replay[0] == (
        (),
        {
            "exp_id": "exp-x",
            "source_toolchain": "v4.29.0",
            "target_toolchain": "v4.35.0",
            "mode": "overlay",
            "run_external": True,
            "save_path": None,
            "archive_path": None,
            "as_json": True,
        },
    )
    assert commands.cmd_replay([]) == ExitCode.USAGE
    assert commands.cmd_replay(["exp-x", "--from"]) == ExitCode.USAGE
    assert commands.cmd_replay(["exp-x", "--archive", "x.ndjson"]) == ExitCode.USAGE

    assert commands.cmd_replay(["--run", "20261218-010000", "--to", "v4.35.0", "--json"]) == ExitCode.OK
    assert seen_replay[1][1]["run_id"] == "20261218-010000"
    assert seen_replay[1][1]["exp_id"] is None
    assert commands.cmd_replay(["exp-x", "--run", "20261218-010000"]) == ExitCode.USAGE


def test_json_and_local_flags_dispatch_cleanly(monkeypatch, entered):
    seen_check = stub(monkeypatch, check, ExitCode.OK)
    assert commands.cmd_check(["exp-x", "v4.29.0", "--json"]) == ExitCode.OK
    assert seen_check == [(("exp-x", ["v4.29.0"]), {"as_json": True})]

    seen_diff = stub(monkeypatch, diff, ExitCode.OK)
    assert commands.cmd_diff(["20261209-031500", "20261210-080000", "--json"]) == ExitCode.OK
    assert seen_diff == [(("20261209-031500", "20261210-080000"), {"as_json": True})]

    seen_doc = stub(monkeypatch, doctor, ExitCode.OK)
    assert commands.cmd_doctor(["--json"]) == ExitCode.OK
    assert seen_doc == [((), {"as_json": True})]

    seen_clean = stub(monkeypatch, clean, ExitCode.OK)
    assert commands.cmd_clean(["--local"]) == ExitCode.OK
    assert seen_clean == [((), {"local_only": True})]


def test_every_registered_command_is_callable_with_a_list():
    assert set(commands.COMMANDS) == {
        "init",
        "mode",
        "list",
        "run",
        "rebuild",
        "diff",
        "check",
        "audit",
        "bisect",
        "fragility",
        "replay",
        "export",
        "import",
        "doctor",
        "clean",
    }
    assert all(callable(handler) for handler in commands.COMMANDS.values())


def test_unknown_command_helper(capsys):
    assert commands.unknown_command("x") == ExitCode.USAGE
    out = capsys.readouterr().out
    assert "Unknown command: 'x'" in out and "xlade --help" in out


def test_sudo_egg_only_reacts_to_the_famous_command(capsys):
    assert commands.egg_sudo(["rm", "-rf", "/", "--no-preserve-root"]) == ExitCode.FAILURE
    assert "This is xLaDe, not Linux." in capsys.readouterr().out

    assert commands.egg_sudo(["rm", "-rf", "/"]) == ExitCode.USAGE
    assert commands.egg_sudo([]) == ExitCode.USAGE


def test_ai_egg(capsys):
    assert commands.egg_ai([]) == ExitCode.OK
    assert "AGI mode on." in capsys.readouterr().out
