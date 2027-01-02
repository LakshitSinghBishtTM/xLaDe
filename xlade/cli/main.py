import sys

from xlade.cli.commands import COMMANDS, EASTER_EGGS, unknown_command
from xlade.cli.exitcodes import ExitCode

VERSION = "2.3.0"
MODEL = "Hippasus"
LICENSE = "GPL-3.0"
FULL_FORM = "eXperimental Lean 4 advanced Development ecosystem"
SEP = "-" * 100


def error(title, message, hint=None):
    print(f"  [error]  {title}: {message}")
    if hint:
        print(f"           {hint}")


def print_bare():
    print(f"""
  {FULL_FORM}

  {SEP}
  Model     {MODEL}
  Version   v{VERSION}
  License   {LICENSE}
  {SEP}

  Tip: Run `xlade --help` for available commands.
""")


def print_help():
    print("""
  USAGE
    xlade <command> [arguments]

  COMMANDS
    init                        Initialise workspace in current directory
    mode <mode>                 Set active mode
    list experiments            Discover available experiments
    list runs                   Show recorded runs
    run <experiment-id>         Run an experiment (--audit records semantic capsule)
    rebuild <run-id>            Recreate the environment of a recorded run and run it again
      --restore                 Rebuild the recorded revision in a separate copy of the project
      --force                   Rebuild the project as it is now, even if it has drifted
    diff <run-a> <run-b>        Show what changed between two recorded runs (--json for CI)
    check <target>              Build an experiment or Lean directory under several toolchains
      <toolchain>...            Toolchains to try, such as v4.29.0 or leanprover/lean4:v4.32.2
    audit <target>              Verify compiled theorem statements, axioms, and leanchecker replay
    bisect <target>             Binary-search breaking toolchains and test zero-edit option shims
    fragility <target>          Compute static and perturbation Proof Fragility Index (PFI)
    replay <target>             Export lean4export CIC proof terms and replay across Lean kernels
    export <run-id> [file]      Pack a recorded run, project, --capsule, and --terms into one file
    import <file>               Add a run packed by export to this workspace
    doctor                      Check dependencies, verification tools, workspace state and history
    clean                       Remove xLaDe workspace state (--local keeps global ~/.xlade/mode)
    --version                   Show the current version
    --help                      Show this help message

  MODES
    experimental                Experiments enabled, warnings enforced
    stable                      Experiments disabled, strict policies
    onboarding                  Experiments disabled, minimal enforcement

  EXAMPLES
    xlade init
    xlade mode experimental
    xlade list experiments
    xlade run exp-003-doc-coverage
    xlade doctor
""")


def dispatch(args):
    if not args:
        print_bare()
        return ExitCode.OK

    name, rest = args[0], args[1:]

    if name in ("--help", "-h"):
        print_help()
        return ExitCode.OK

    if name in ("--version", "-v"):
        print(f"  xLaDe v{VERSION}")
        return ExitCode.OK

    handler = COMMANDS.get(name) or EASTER_EGGS.get(name)
    if handler is None:
        return unknown_command(name)
    return handler(rest)


def main(argv=None):
    """Run the CLI and return an exit code for sys.exit()."""
    args = sys.argv[1:] if argv is None else argv
    try:
        return int(dispatch(args))
    except KeyboardInterrupt:
        print("\n  [cancelled]")
        return int(ExitCode.INTERRUPTED)
    except PermissionError as exc:
        error("Permission denied", str(exc), "Check file permissions and try again.")
        return int(ExitCode.PERMISSION)
    except OSError as exc:
        error("I/O error", str(exc))
        return int(ExitCode.IO)
    except Exception as exc:
        error("Unexpected error", f"{type(exc).__name__}: {exc}")
        return int(ExitCode.INTERNAL)


if __name__ == "__main__":
    sys.exit(main())
