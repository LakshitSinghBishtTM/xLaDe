import os
import tempfile

from xlade.cli.exitcodes import ExitCode
from xlade.core import audit, bundle, replay, restore, runs

SEP = "-" * 100


def run(run_id, path=None, include_capsule=False, include_terms=False):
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

    recorded = record.get("environment")
    if not isinstance(recorded, dict):
        print(f"  [error]  Run record {run_id} is incomplete and cannot be exported.")
        return ExitCode.CONFIG

    target = path or f"{run_id}.tar"
    if os.path.exists(target):
        print(f"  [error]  {target} already exists.")
        print("           Choose another file name, or remove it first.")
        return ExitCode.USAGE

    # The scratch directory holds the project checkout and its bundle while the archive is written.
    capsule = record.get("capsule") if include_capsule else None
    if include_capsule and capsule is None and recorded.get("project_dir"):
        candidate_dir = recorded.get("project_dir")
        if os.path.isdir(candidate_dir):
            probed = audit.audit_project(candidate_dir, build_if_missing=False)
            if "error" not in probed:
                capsule = probed

    with tempfile.TemporaryDirectory(dir=".xlade") as scratch:
        project_bundle = _project_bundle(run_id, recorded, scratch)
        if isinstance(project_bundle, ExitCode):
            return project_bundle

        terms_archive = None
        terms_manifest = None
        if include_terms and recorded.get("project_dir") and os.path.isdir(recorded.get("project_dir")):
            staged_terms = os.path.join(scratch, "terms.ndjson.gz")
            exp_res = replay.export_project_terms(
                recorded["project_dir"],
                out_ndjson_path=staged_terms,
                source_toolchain=recorded.get("lean_toolchain"),
                build_if_missing=False,
            )
            if exp_res.get("exported"):
                terms_archive = staged_terms
                terms_manifest = exp_res.get("raw_manifest_tsv", "")

        bundle.create(
            target,
            record,
            project_bundle,
            capsule=capsule,
            terms_archive=terms_archive,
            terms_manifest=terms_manifest,
        )

    print()
    print(f"  Exported run:        {run_id}")
    print(f"  File:                {target} ({os.path.getsize(target)} bytes)")
    print(f"  Project:             {'included, as a git bundle' if project_bundle else 'not included'}")
    if include_capsule:
        print(f"  Capsule:             {'included (capsule.json)' if capsule else 'not available'}")
    if include_terms:
        print(f"  Kernel proof terms:  {'included (terms.ndjson.gz)' if terms_archive else 'not available'}")
    print(f"  {SEP}")
    print("  Import it elsewhere with: xlade import <file>")
    print()
    return ExitCode.OK


def _project_bundle(run_id, recorded, scratch):
    """
    Make a git bundle of the run's project at its recorded revision.

    Returns the bundle's path, None if the run has no project to bundle, or an
    ExitCode after printing why the bundle could not be made.
    """
    revision = recorded.get("project_rev")
    if not revision:
        print("  [warn]   This run recorded no project revision, so only the run record is exported.")
        return None

    source = restore.source_for(run_id, recorded.get("project_dir"))
    if source is None:
        print("  [warn]   The project is not available, so only the run record is exported.")
        return None

    # A run that was itself imported already has its bundle.
    if source == restore.bundle_path(run_id):
        return source

    checkout = os.path.join(scratch, "checkout")
    out = os.path.join(scratch, "project.bundle")
    problem = restore.project_at(source, revision, checkout) or restore.bundle_head(checkout, out)
    if problem:
        print(f"  [error]  Could not bundle the project: {problem}")
        return ExitCode.ENVIRONMENT
    return out
