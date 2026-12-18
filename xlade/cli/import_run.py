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
        staged_terms = os.path.join(scratch, "terms.ndjson.gz")
        try:
            record = bundle.read(path, staged, terms_dest=staged_terms)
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
        has_terms = os.path.isfile(staged_terms)
        if has_project:
            os.makedirs(restore.BUNDLES_DIR, exist_ok=True)
            os.replace(staged, restore.bundle_path(run_id))
        terms_target = os.path.join(".xlade", "terms", f"{run_id}.ndjson.gz")
        if has_terms:
            os.makedirs(os.path.dirname(terms_target), exist_ok=True)
            os.replace(staged_terms, terms_target)
            if os.path.isfile(f"{staged_terms}.manifest.tsv"):
                os.replace(f"{staged_terms}.manifest.tsv", f"{terms_target}.manifest.tsv")
            record["terms_archive"] = terms_target
        try:
            runs.save(record)
        except OSError:
            if has_project:
                os.remove(restore.bundle_path(run_id))
            if has_terms and os.path.isfile(terms_target):
                os.remove(terms_target)
            raise

    print()
    print(f"  Imported run:        {run_id}")
    print(f"  Experiment:          {exp_id}")
    print(f"  Recorded status:     {record.get('status', 'unknown')}")
    print(f"  Project:             {'included, as a git bundle' if has_project else 'not included'}")
    if isinstance(record.get("capsule"), dict) and record["capsule"].get("semantic_sha256"):
        print(f"  Capsule:             included ({record['capsule']['semantic_sha256'][:12]})")
    if has_terms:
        print(f"  Kernel proof terms:  included ({terms_target})")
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
