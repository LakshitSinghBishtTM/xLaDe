import os
import re

from xlade.cli import run as run_cli
from xlade.cli.exitcodes import ExitCode
from xlade.core import environment, lean

SEP = "-" * 100
LINE_WIDTH = 90

# owner/name:tag, such as leanprover/lean4:v4.29.0. It may not start with a dash, which elan would read as an option.
_TOOLCHAIN = re.compile(r"[A-Za-z0-9_][\w.\-]*/[\w.\-]+:[\w.\-]+")


def normalize(toolchain):
    """Accept v4.29.0, 4.29.0, stable or nightly-2026-01-31 as well as a full toolchain name."""
    if ":" in toolchain:
        return toolchain
    if toolchain.startswith("nightly-"):
        return f"leanprover/lean4-nightly:{toolchain}"
    if toolchain[:1].isdigit():
        toolchain = f"v{toolchain}"
    return f"leanprover/lean4:{toolchain}"


def first_error(output):
    """The first line of Lean's or Lake's output that reports an error, else the last line printed."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    chosen = next((line for line in lines if "error:" in line.lower()), lines[-1] if lines else "no output")
    return chosen if len(chosen) <= LINE_WIDTH else chosen[: LINE_WIDTH - 3] + "..."


def run(exp_id, toolchains):
    loaded = run_cli.load_experiment(exp_id)
    if isinstance(loaded, ExitCode):
        return loaded
    config, exp_path, mode = loaded

    exp_type, entry = config.get("type"), config.get("entry")
    if exp_type not in ("script-policy", "lean-policy") or not entry:
        print(f"  [error]  Experiment '{exp_id}' has no entry point to run under a toolchain.")
        return ExitCode.CONFIG
    if exp_type == "script-policy" and not os.path.isfile(entry):
        print(f"  [error]  Entry script not found: {entry}")
        return ExitCode.CONFIG

    names = list(dict.fromkeys(normalize(toolchain) for toolchain in toolchains))
    for name in names:
        if not _TOOLCHAIN.fullmatch(name):
            print(f"  [error]  Not a toolchain: {name}")
            print("           Try something like v4.29.0 or leanprover/lean4:v4.29.0.")
            return ExitCode.USAGE

    print()
    print(f"  Checking experiment: {exp_id}")
    print(f"  Mode:                {mode}")
    print(f"  Toolchains:          {len(names)}")
    print(f"  {SEP}")

    failures = []
    for name in names:
        outcome = environment.ensure_toolchain(name)
        if outcome == "no-elan":
            print("  [error]  elan not found -- cannot switch toolchains.")
            print("           Install elan first:")
            print("           curl https://elan.lean-lang.org/elan-init.sh -sSf | sh")
            print()
            return ExitCode.DEPENDENCY
        if outcome == "failed":
            print(f"  [skip]   {name}")
            print("           elan could not install it.")
            failures.append(name)
            continue

        result = _execute(exp_type, entry, exp_path, name)
        if result:
            print(f"  [pass]   {name}")
        else:
            print(f"  [fail]   {name}")
            print(f"           {first_error(result.stdout + result.stderr)}")
            failures.append(name)

    print(f"  {SEP}")
    if failures:
        print(f"  First failure: {failures[0]}  ({len(failures)} of {len(names)} did not pass)")
    else:
        print("  [pass]   The experiment passed under every toolchain.")
    print()
    return ExitCode.FAILURE if failures else ExitCode.OK


def _execute(exp_type, entry, exp_path, toolchain):
    """Run the entry point with elan told to use this toolchain, capturing what it prints."""
    env = {"ELAN_TOOLCHAIN": toolchain}
    if exp_type == "script-policy":
        return lean.run_script(entry, passthrough=False, env=env)
    return lean.run_lake_script("enforceReview", cwd=exp_path, passthrough=False, env=env)
