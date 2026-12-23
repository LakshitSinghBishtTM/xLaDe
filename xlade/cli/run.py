import os
import time
import tomllib

from xlade.cli.exitcodes import ExitCode
from xlade.core import audit, environment, lean, metrics, restore, runs

SEP = "-" * 100

STATUS_EXIT_CODES = {
    "success": ExitCode.OK,
    "simulated": ExitCode.OK,
    "failed": ExitCode.FAILURE,
    "error": ExitCode.CONFIG,
    "skipped": ExitCode.DEPENDENCY,
}


def _is_plain_name(exp_id):
    """An experiment id names a directory inside experiments/, never a path."""
    return exp_id not in ("", ".", "..") and os.path.basename(exp_id) == exp_id


def load_experiment(exp_id):
    """
    Find an experiment and check that it may run in the current mode.

    Returns (config, exp_path, mode), or an ExitCode after printing why it cannot run.
    """
    if not os.path.isdir(".xlade"):
        print("  [error]  Workspace not initialised.")
        print("           Run 'xlade init' in this project.")
        return ExitCode.ENVIRONMENT

    exp_path = os.path.join("experiments", exp_id)
    if not _is_plain_name(exp_id) or not os.path.isdir(exp_path):
        print(f"  [error]  Experiment not found: {exp_id}")
        print("           Run 'xlade list experiments' to see available experiments.")
        return ExitCode.USAGE

    config_path = os.path.join(exp_path, "experiment.toml")
    if not os.path.exists(config_path):
        print(f"  [error]  No experiment.toml found for {exp_id}")
        return ExitCode.CONFIG

    try:
        with open(config_path, "rb") as f:
            config = tomllib.load(f)
    except Exception as e:
        print(f"  [error]  Failed to parse experiment.toml: {e}")
        return ExitCode.CONFIG

    home = os.path.expanduser("~")
    mode_file = os.path.join(home, ".xlade", "mode")

    current_mode = "unknown"
    if os.path.exists(mode_file):
        with open(mode_file) as f:
            current_mode = f.read().strip()

    allowed_modes = config.get("allowed_modes", [])
    if allowed_modes and current_mode not in allowed_modes:
        print(f"  [error]  Experiment '{exp_id}' is not allowed in mode: {current_mode}")
        print(f"           Allowed modes: {', '.join(allowed_modes)}")
        return ExitCode.FAILURE

    return config, exp_path, current_mode


def run(exp_id, rebuilt_from=None, project_dir=None, with_audit=False):
    loaded = load_experiment(exp_id)
    if isinstance(loaded, ExitCode):
        return loaded
    config, exp_path, current_mode = loaded

    lean_toolchain = config.get("lean_toolchain", "unspecified")
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    exp_type = config.get("type", "unknown")
    entry = config.get("entry", None)
    snapshot = environment.capture(exp_path, config, project_dir=project_dir)

    print()
    print(f"  Running experiment:  {exp_id}")
    print(f"  Mode:                {current_mode}")
    print(f"  Toolchain:           {lean_toolchain}")
    print(f"  Timestamp:           {timestamp}")
    print(f"  {SEP}")

    mismatch = environment.declared_mismatch(snapshot)
    if mismatch:
        print(f"  [warn]   {mismatch}")
        print("           The project's own lean-toolchain is what Lake will use.")

    status = _execute(exp_type, entry, exp_path, project_dir)

    capsule = None
    if with_audit and status == "success":
        audit_target = project_dir or snapshot.get("project_dir")
        if audit_target:
            capsule = audit.audit_project(audit_target, build_if_missing=False)
            if capsule.get("sound"):
                print(
                    f"  [audit]  sound ({capsule['counts']['user_theorems']} theorems, "
                    f"digest {capsule['semantic_sha256'][:12]})"
                )
            elif "error" in capsule:
                print(f"  [warn]   Semantic audit skipped: {capsule['error']}")
            else:
                print(f"  [warn]   Semantic audit flagged hazards: {', '.join(capsule['trust_hazards'])}")

    print(f"  {SEP}")
    print(f"  Status: {status}")
    print()

    with open(".xlade/last-run", "w") as f:
        f.write(exp_id + "\n")

    run_id = _write_record(exp_id, current_mode, timestamp, config, status, snapshot, rebuilt_from, capsule=capsule)
    _write_metrics(exp_id, current_mode, lean_toolchain, timestamp, config, status, run_id)
    return STATUS_EXIT_CODES.get(status, ExitCode.FAILURE)


def _execute(exp_type, entry, exp_path, project_dir=None):
    if exp_type == "script-policy" and entry:
        if not os.path.isfile(entry):
            print(f"  [error]  Entry script not found: {entry}")
            return "error"

        # A restored project is handed to the script, which builds there instead of in the live checkout.
        extra = {"env": {restore.PROJECT_DIR_ENV: os.path.abspath(project_dir)}} if project_dir else {}
        result = lean.run_script(entry, passthrough=True, **extra)
        return "success" if result else "failed"

    if exp_type == "lean-policy" and entry:
        has_lakefile = os.path.isfile(os.path.join(exp_path, "lakefile.lean")) or os.path.isfile(
            os.path.join(exp_path, "lakefile.toml")
        )
        if has_lakefile and not environment.lakefile_defines_script(exp_path, "enforceReview"):
            result = lean.run_lake_build(cwd=exp_path, passthrough=False)
        else:
            result = lean.run_lake_script("enforceReview", cwd=exp_path, passthrough=False)
        if not result.success and "not found on PATH" in result.stderr:
            print("  [skip]  lake not found -- cannot run lean-policy experiment.")
            print("          Install Lean 4 and Lake via elan:")
            print("          curl https://elan.lean-lang.org/elan-init.sh -sSf | sh")
            return "skipped"

        for line in (result.stdout + result.stderr).splitlines():
            if line.strip():
                print(f"  {line}")

        return "success" if result else "failed"

    print("  Execution: simulated (no entry point defined)")
    return "simulated"


def _write_record(exp_id, mode, timestamp, config, status, snapshot, rebuilt_from, capsule=None):
    """Save the run record that `xlade rebuild` replays. Returns the run id, or None if it could not be saved."""
    run_id = runs.new_run_id()
    record = {
        "run_id": run_id,
        "experiment_id": exp_id,
        "experiment_name": config.get("name", exp_id),
        "type": config.get("type", "unknown"),
        "mode": mode,
        "timestamp": timestamp,
        "status": status,
        "rebuilt_from": rebuilt_from,
        "environment": snapshot,
    }
    if capsule is not None:
        record["capsule"] = capsule
    try:
        runs.save(record)
    except OSError as e:
        print(f"  [warn]  Could not save run record: {e}")
        return None
    return run_id


def _write_metrics(exp_id, mode, lean_toolchain, timestamp, config, status, run_id=None):
    metrics.append(
        {
            "experiment_id": exp_id,
            "experiment_name": config.get("name", exp_id),
            "type": config.get("type", "unknown"),
            "mode": mode,
            "lean_toolchain": lean_toolchain,
            "timestamp": timestamp,
            "status": status,
            "run_id": run_id,
        }
    )
