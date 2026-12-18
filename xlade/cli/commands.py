import os

from xlade.cli import (
    audit,
    bisect,
    check,
    clean,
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
    with_audit = "--audit" in args
    rest = [a for a in args if a != "--audit"]
    if not rest:
        return usage(
            "xlade run <experiment-id> [--audit]",
            tip="Run 'xlade list experiments' to see available experiments.",
        )
    workspace.enter()
    if with_audit:
        return _code(run.run(rest[0], with_audit=True))
    return _code(run.run(rest[0]))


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
    include_capsule = "--capsule" in args
    include_terms = "--terms" in args
    rest = [a for a in args if a not in ("--capsule", "--terms")]
    if not 1 <= len(rest) <= 2:
        return usage(
            "xlade export <run-id> [file] [--capsule] [--terms]",
            tip="Run 'xlade list runs' to see recorded runs.",
        )
    # Entering the workspace changes directory, so file names are made absolute first.
    target = os.path.abspath(rest[1]) if len(rest) == 2 else None
    workspace.enter()
    kwargs = {}
    if include_capsule:
        kwargs["include_capsule"] = True
    if include_terms:
        kwargs["include_terms"] = True
    return _code(export_run.run(rest[0], target, **kwargs))


def cmd_import(args):
    if len(args) != 1:
        return usage("xlade import <file>", tip="Make a bundle with 'xlade export <run-id>'.")
    path = os.path.abspath(args[0])
    workspace.enter()
    return _code(import_run.run(path))


def cmd_audit(args):
    fresh = "--fresh" in args
    as_json = "--json" in args
    toolchain = None
    positional = []
    idx = 0
    while idx < len(args):
        token = args[idx]
        if token in ("--fresh", "--json"):
            idx += 1
        elif token == "--toolchain":
            if idx + 1 >= len(args):
                return usage("xlade audit <experiment-id> [--fresh] [--toolchain <tc>] [--json]")
            toolchain = args[idx + 1]
            idx += 2
        else:
            positional.append(token)
            idx += 1
    if len(positional) != 1:
        return usage(
            "xlade audit <experiment-id> [--fresh] [--toolchain <tc>] [--json]",
            tip="Audits compiled theorems, transitive axioms, and leanchecker replay.",
        )
    workspace.enter()
    return _code(audit.run(positional[0], fresh=fresh, toolchain=toolchain, as_json=as_json))


def cmd_bisect(args):
    no_shim = "--no-shim" in args
    as_json = "--json" in args
    positional = [a for a in args if a not in ("--no-shim", "--json")]
    if len(positional) < 3:
        return usage(
            "xlade bisect <experiment-id> <toolchain-good> <toolchain-bad>... [--no-shim] [--json]",
            tip="Provide an experiment id followed by at least 2 ordered toolchains.",
        )
    workspace.enter()
    return _code(bisect.run(positional[0], positional[1:], try_shims=not no_shim, as_json=as_json))


def cmd_fragility(args):
    static_only = "--static-only" in args
    as_json = "--json" in args
    toolchain = None
    positional = []
    idx = 0
    while idx < len(args):
        token = args[idx]
        if token in ("--static-only", "--json"):
            idx += 1
        elif token == "--toolchain":
            if idx + 1 >= len(args):
                return usage("xlade fragility <experiment-id> [--static-only] [--toolchain <tc>] [--json]")
            toolchain = args[idx + 1]
            idx += 2
        else:
            positional.append(token)
            idx += 1
    if len(positional) != 1:
        return usage(
            "xlade fragility <experiment-id> [--static-only] [--toolchain <tc>] [--json]",
            tip="Computes the static + chaos perturbation Proof Fragility Index (PFI).",
        )
    workspace.enter()
    return _code(fragility.run(positional[0], static_only=static_only, toolchain=toolchain, as_json=as_json))


def cmd_replay(args):
    run_external = "--external" in args
    as_json = "--json" in args
    source_tc = None
    target_tc = None
    mode_arg = "all"
    save_path = None
    archive_path = None
    positional = []
    idx = 0
    syntax = (
        "xlade replay (<experiment-id> | --archive <file>) "
        "[--from <tc>] [--to <tc>] [--mode <overlay|bridged|foundation|all>] "
        "[--save <file>] [--external] [--json]"
    )
    while idx < len(args):
        token = args[idx]
        if token in ("--external", "--json"):
            idx += 1
        elif token in ("--from", "--to", "--mode", "--save", "--archive"):
            if idx + 1 >= len(args):
                return usage(syntax)
            val = args[idx + 1]
            if token == "--from":
                source_tc = val
            elif token == "--to":
                target_tc = val
            elif token == "--mode":
                mode_arg = val
            elif token == "--save":
                save_path = os.path.abspath(val)
            elif token == "--archive":
                archive_path = os.path.abspath(val)
            idx += 2
        else:
            positional.append(token)
            idx += 1

    if (archive_path is None and len(positional) != 1) or (archive_path is not None and positional):
        return usage(
            syntax,
            tip="Exports lean4export 3.1.0 CIC proof terms and replays them directly in a target kernel.",
        )

    workspace.enter()
    exp_id = positional[0] if positional else None
    return _code(
        replay.run(
            exp_id=exp_id,
            source_toolchain=source_tc,
            target_toolchain=target_tc,
            mode=mode_arg,
            run_external=run_external,
            save_path=save_path,
            archive_path=archive_path,
            as_json=as_json,
        )
    )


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
    "audit": cmd_audit,
    "bisect": cmd_bisect,
    "fragility": cmd_fragility,
    "replay": cmd_replay,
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
