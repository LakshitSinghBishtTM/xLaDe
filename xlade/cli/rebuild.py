import os
import tomllib

from xlade.cli import run as run_cli
from xlade.cli.exitcodes import ExitCode
from xlade.core import environment
from xlade.core import restore as restoring
from xlade.core import runs

SEP = "-" * 100


def run(run_id, force=False, restore=False):
    if restore and force:
        print("  [error]  --restore and --force cannot be combined.")
        print("           --restore rebuilds the recorded revision; --force rebuilds the project as it is now.")
        return ExitCode.USAGE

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

    project_dir = None
    if restore:
        project_dir = _restore(run_id, config, recorded)
        if isinstance(project_dir, ExitCode):
            return project_dir

    current = environment.capture(exp_path, config, project_dir=project_dir)
    drift = environment.compare(recorded, current)

    if drift:
        for line in drift:
            print(f"  [drift]  {line}")
        print(f"  {SEP}")
        if restore:
            print("  [error]  The recorded revision does not match the recorded run.")
            print("           The run most likely had uncommitted changes, which no revision can restore.")
            print()
            return ExitCode.ENVIRONMENT
        if not force:
            print("  [error]  The project no longer matches the recorded run.")
            print("           xLaDe never modifies Lean projects, so restore the recorded state yourself:")
            print("           the toolchain, manifest or git revision listed above.")
            if recorded.get("project_rev"):
                print("           Use --restore to rebuild the recorded revision in a separate copy instead.")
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
    return run_cli.run(exp_id, rebuilt_from=run_id, project_dir=project_dir)


def _entry_builds_where_told(config):
    """True if the entry script builds in $XLADE_PROJECT_DIR, so it can build a restored copy."""
    entry = config.get("entry")
    if config.get("type") != "script-policy" or not isinstance(entry, str):
        return False
    try:
        with open(entry, encoding="utf-8") as f:
            return restoring.PROJECT_DIR_ENV in f.read()
    except OSError, UnicodeDecodeError:
        return False


def _restore(run_id, config, recorded):
    """
    Recreate the recorded project revision in .xlade/restores/.

    Returns the restored directory, or an ExitCode after printing why that is not possible.
    """
    revision = recorded.get("project_rev")
    if not revision:
        print("  [error]  This run recorded no project revision, so there is nothing to restore.")
        print("           Only a project that is its own git checkout, such as a submodule, has one.")
        print()
        return ExitCode.ENVIRONMENT

    if not _entry_builds_where_told(config):
        print("  [error]  This experiment cannot be restored.")
        print(f"           Its entry script does not use ${restoring.PROJECT_DIR_ENV},")
        print("           so it would build the live project instead of the restored copy.")
        print()
        return ExitCode.CONFIG

    source = restoring.source_for(run_id, recorded.get("project_dir"))
    if source is None:
        print("  [error]  The project is not available to restore from.")
        print("           Check out the project, or import the run's bundle with: xlade import <file>")
        print()
        return ExitCode.ENVIRONMENT

    dest = restoring.restore_dir(run_id)
    print(f"  [info]   Restoring {revision[:12]} from {source}")
    problem = restoring.project_at(source, revision, dest)
    if problem:
        print(f"  [error]  Could not restore the project: {problem}")
        print()
        return ExitCode.ENVIRONMENT
    print(f"  [info]   Restored into {dest}")
    return dest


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
