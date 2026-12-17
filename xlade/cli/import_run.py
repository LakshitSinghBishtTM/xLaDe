import os
import tempfile

from xlade.cli.exitcodes import ExitCode
from xlade.core import bundle, restore, runs

SEP = "-" * 100


def run(path):
    if not os.path.isdir(".xlade"):
        print("  [error]  Workspace not initialised.")
        print("           Run 'xlade init' in this project.")
        return ExitCode.ENVIRONMENT

    if not os.path.isfile(path):
        print(f"  [error]  File not found: {path}")
        return ExitCode.USAGE

    # The project is unpacked into a scratch directory first, so nothing is kept unless the whole bundle is good.
    with tempfile.TemporaryDirectory(dir=".xlade") as scratch:
        staged = os.path.join(scratch, "project.bundle")
        try:
            record = bundle.read(path, staged)
        except bundle.BundleError as e:
            print(f"  [error]  {e}")
            return ExitCode.USAGE

        problem = _problem_with(record)
        if problem:
            print(f"  [error]  {problem}")
            return ExitCode.CONFIG

        run_id, exp_id = record["run_id"], record["experiment_id"]
        if run_id in runs.list_ids():
            print(f"  [error]  Run {run_id} is already recorded here.")
            return ExitCode.USAGE

        has_project = os.path.isfile(staged)
        if has_project:
            os.makedirs(restore.BUNDLES_DIR, exist_ok=True)
            os.replace(staged, restore.bundle_path(run_id))
        try:
            runs.save(record)
        except OSError:
            if has_project:
                os.remove(restore.bundle_path(run_id))
            raise

    print()
    print(f"  Imported run:        {run_id}")
    print(f"  Experiment:          {exp_id}")
    print(f"  Recorded status:     {record.get('status', 'unknown')}")
    print(f"  Project:             {'included, as a git bundle' if has_project else 'not included'}")
    if isinstance(record.get("capsule"), dict) and record["capsule"].get("semantic_sha256"):
        print(f"  Capsule:             included ({record['capsule']['semantic_sha256'][:12]})")
    print(f"  {SEP}")
    if not os.path.isfile(os.path.join("experiments", exp_id, "experiment.toml")):
        print(f"  [warn]   Experiment {exp_id} is not in experiments/ here; a rebuild needs it.")
    print("  [warn]   A rebuild runs the project's own build files. Only import bundles you trust.")
    print(f"  Rebuild it with: xlade rebuild {run_id}{' --restore' if has_project else ''}")
    print()
    return ExitCode.OK


def _problem_with(record):
    """Why a record cannot be imported, or None."""
    run_id, exp_id = record.get("run_id"), record.get("experiment_id")
    if not isinstance(run_id, str) or not runs.is_valid_id(run_id):
        return "The bundle's run id is not valid."
    if not isinstance(exp_id, str) or os.path.basename(exp_id) != exp_id or exp_id in ("", ".", ".."):
        return "The bundle's experiment id is not valid."
    if not isinstance(record.get("environment"), dict):
        return "The bundle's run record is incomplete."
    return None
