import os
import tomllib

from xlade.cli import run as run_cli
from xlade.cli.exitcodes import ExitCode
from xlade.core import environment, runs

SEP = "-" * 100


def run(run_id, force=False):
    if not os.path.isdir(".xlade"):
        print("  [error]  Workspace not initialised.")
        print("           Run 'xlade init' in this project.")
        return ExitCode.ENVIRONMENT

    try:
        record = runs.load(run_id)
    except ValueError as e:
        print(f"  [error]  {e}")
        print("           Run 'xlade list runs' to see recorded runs.")
        return ExitCode.USAGE

    if record is None:
        print(f"  [error]  Run not found: {run_id}")
        print("           Run 'xlade list runs' to see recorded runs.")
        return ExitCode.USAGE

    exp_id = record.get("experiment_id")
    recorded = record.get("environment")
    if not isinstance(exp_id, str) or os.path.basename(exp_id) != exp_id or not isinstance(recorded, dict):
        print(f"  [error]  Run record {run_id} is incomplete and cannot be rebuilt.")
        return ExitCode.CONFIG

    exp_path = os.path.join("experiments", exp_id)
    config_path = os.path.join(exp_path, "experiment.toml")
    if not os.path.isfile(config_path):
        print(f"  [error]  Experiment no longer exists: {exp_id}")
        print("           A run can only be rebuilt while its experiment is in experiments/.")
        return ExitCode.ENVIRONMENT

    try:
        with open(config_path, "rb") as f:
            config = tomllib.load(f)
    except Exception as e:
        print(f"  [error]  Failed to parse experiment.toml: {e}")
        return ExitCode.CONFIG

    _print_recorded(run_id, exp_id, record, recorded)

    current = environment.capture(exp_path, config)
    drift = environment.compare(recorded, current)

    if drift:
        for line in drift:
            print(f"  [drift]  {line}")
        print(f"  {SEP}")
        if not force:
            print("  [error]  The project no longer matches the recorded run.")
            print("           xLaDe never modifies Lean projects, so restore the recorded state yourself:")
            print("           the toolchain, manifest or git revision listed above.")
            print("           Use --force to rebuild against the project as it is now.")
            print()
            return ExitCode.ENVIRONMENT
        print("  [warn]   --force given: rebuilding against the current project, not the recorded one.")

    if recorded.get("project_dirty"):
        print("  [warn]   The recorded run had uncommitted changes in the project,")
        print("           so its revision alone cannot reproduce it exactly.")

    for line in environment.host_differences(recorded, current):
        print(f"  [warn]   host {line}")

    # After drift handling the two agree, or the user forced it; either way the
    # toolchain the build will use is the one the project asks for now.
    toolchain = current["toolchain"]

    if environment.is_pinned(toolchain):
        outcome = environment.ensure_toolchain(toolchain)
        if outcome == "no-elan":
            print("  [error]  elan not found -- cannot install the recorded toolchain.")
            print("           Install elan first:")
            print("           curl https://elan.lean-lang.org/elan-init.sh -sSf | sh")
            print()
            return ExitCode.DEPENDENCY
        if outcome == "failed":
            print(f"  [error]  elan could not install {toolchain}.")
            print()
            return ExitCode.FAILURE
        print(f"  [info]   Toolchain {toolchain}: {outcome}")
    else:
        print(f"  [warn]   Toolchain '{toolchain}' is a moving channel, not a version.")
        print("           This run cannot be reproduced exactly; pin a version in lean-toolchain.")

    print(f"  {SEP}")
    return run_cli.run(exp_id, rebuilt_from=run_id)


def _print_recorded(run_id, exp_id, record, recorded):
    packages = (recorded.get("manifest") or {}).get("packages", [])
    revision = recorded.get("project_rev")

    print()
    print(f"  Rebuilding run:      {run_id}")
    print(f"  Experiment:          {exp_id}")
    print(f"  Recorded status:     {record.get('status', 'unknown')}")
    print(f"  Recorded at:         {record.get('timestamp', 'unknown')}")
    print(f"  Toolchain:           {recorded.get('toolchain', 'unknown')}")
    print(f"  Project revision:    {revision[:12] if revision else 'not recorded'}")
    print(f"  Dependencies:        {len(packages)} pinned in lake-manifest.json")
    print(f"  {SEP}")
