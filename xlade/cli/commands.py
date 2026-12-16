import os

from xlade.cli import (
    check,
    clean,
    diff,
    doctor,
    export_run,
    import_run,
    init,
    list_experiments,
    list_runs,
    mode,
    rebuild,
    run,
)
from xlade.cli.exitcodes import ExitCode
from xlade.core import workspace


def _code(result):
    """Modules that return nothing count as success; ints pass through."""
    return ExitCode.OK if result is None else result


def usage(text, tip=None):
    print(f"  Usage: {text}")
    if tip:
        print(f"  Tip:   {tip}")
    return ExitCode.USAGE


def unknown_command(name):
    print(f"  [error]  Unknown command: '{name}'")
    print("           Run 'xlade --help' for available commands.")
    return ExitCode.USAGE


# --- Commands -----------------------------------------------------------------


def cmd_init(args):
    return _code(init.run())


def cmd_mode(args):
    if not args:
        return usage("xlade mode <stable|experimental|onboarding>")
    return _code(mode.run(args[0]))


def cmd_list(args):
    if not args:
        return usage("xlade list <experiments|runs>")
    workspace.enter()
    if args[0] == "experiments":
        return _code(list_experiments.run())
    if args[0] == "runs":
        return _code(list_runs.run())
    print(f"  [error]  Unknown list target: '{args[0]}'")
    print("           Try: xlade list experiments, or xlade list runs")
    return ExitCode.USAGE


def cmd_run(args):
    if not args:
        return usage(
            "xlade run <experiment-id>",
            tip="Run 'xlade list experiments' to see available experiments.",
        )
    workspace.enter()
    return _code(run.run(args[0]))


def cmd_rebuild(args):
    force, restore = "--force" in args, "--restore" in args
    ids = [a for a in args if a not in ("--force", "--restore")]
    if len(ids) != 1:
        return usage(
            "xlade rebuild <run-id> [--force | --restore]",
            tip="Run 'xlade list runs' to see recorded runs.",
        )
    workspace.enter()
    return _code(rebuild.run(ids[0], force=force, restore=restore))


def cmd_check(args):
    if len(args) < 2:
        return usage(
            "xlade check <experiment-id> <toolchain>...",
            tip="A toolchain looks like v4.29.0 or leanprover/lean4:v4.29.0.",
        )
    workspace.enter()
    return _code(check.run(args[0], args[1:]))


def cmd_diff(args):
    if len(args) != 2:
        return usage(
            "xlade diff <run-a> <run-b>",
            tip="Run 'xlade list runs' to see recorded runs.",
        )
    workspace.enter()
    return _code(diff.run(args[0], args[1]))


def cmd_export(args):
    if not 1 <= len(args) <= 2:
        return usage(
            "xlade export <run-id> [file]",
            tip="Run 'xlade list runs' to see recorded runs.",
        )
    # Entering the workspace changes directory, so file names are made absolute first.
    target = os.path.abspath(args[1]) if len(args) == 2 else None
    workspace.enter()
    return _code(export_run.run(args[0], target))


def cmd_import(args):
    if len(args) != 1:
        return usage("xlade import <file>", tip="Make a bundle with 'xlade export <run-id>'.")
    path = os.path.abspath(args[0])
    workspace.enter()
    return _code(import_run.run(path))


def cmd_doctor(args):
    workspace.enter()
    return _code(doctor.run())


def cmd_clean(args):
    return _code(clean.run())


COMMANDS = {
    "init": cmd_init,
    "mode": cmd_mode,
    "list": cmd_list,
    "run": cmd_run,
    "rebuild": cmd_rebuild,
    "diff": cmd_diff,
    "check": cmd_check,
    "export": cmd_export,
    "import": cmd_import,
    "doctor": cmd_doctor,
    "clean": cmd_clean,
}


# --- Easter eggs -----------------------------------------


def egg_sudo(args):
    if args != ["rm", "-rf", "/", "--no-preserve-root"]:
        return unknown_command("sudo")
    print("  [warn]    This is xLaDe, not Linux.")
    print("  [warn]    Command failed.")
    return ExitCode.FAILURE


def egg_ai(args):
    print("  [activated]  Secret mode enabled.")
    print("               AGI mode on.")
    return ExitCode.OK


EASTER_EGGS = {
    "sudo": egg_sudo,
    "ai": egg_ai,
}
