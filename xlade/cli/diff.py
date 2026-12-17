import os

from xlade.cli.exitcodes import ExitCode
from xlade.core import audit, environment, runs

SEP = "-" * 100
NAMES = ("run A", "run B")


def run(run_a, run_b):
    if not os.path.isdir(".xlade"):
        print("  [error]  Workspace not initialised.")
        print("           Run 'xlade init' in this project.")
        return ExitCode.ENVIRONMENT

    records = []
    for run_id in (run_a, run_b):
        record = _load(run_id)
        if isinstance(record, ExitCode):
            return record
        records.append(record)
    first, second = records

    print()
    print(f"  A  {_describe(run_a, first)}")
    print(f"  B  {_describe(run_b, second)}")
    print(f"  {SEP}")

    for line in _run_differences(first, second):
        print(f"  [diff]   {line}")

    old, new = first["environment"], second["environment"]
    changes = environment.compare(old, new, names=NAMES)
    changes += [f"host {line}" for line in environment.host_differences(old, new, names=NAMES)]
    changes += audit.compare_capsules(first.get("capsule"), second.get("capsule"), names=NAMES)
    for line in changes:
        print(f"  [diff]   {line}")
    if not changes:
        print("  [same]   Both runs used the same environment.")

    print()
    return ExitCode.OK


def _load(run_id):
    """Return the record of a run, or an ExitCode after printing why it cannot be compared."""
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

    if not isinstance(record.get("environment"), dict):
        print(f"  [error]  Run record {run_id} is incomplete and cannot be compared.")
        return ExitCode.CONFIG
    return record


def _describe(run_id, record):
    parts = (run_id, record.get("experiment_id"), record.get("status"), record.get("timestamp"))
    return "  ".join(str(part) if part else "unknown" for part in parts)


def _run_differences(first, second):
    """What differs about the runs themselves, apart from their environments."""
    lines = []
    for label, key in (("experiment", "experiment_id"), ("mode", "mode"), ("status", "status")):
        if first.get(key) != second.get(key):
            lines.append(f"{label}: {first.get(key)} -> {second.get(key)}")

    old, new = first["environment"].get("xlade_version"), second["environment"].get("xlade_version")
    if old != new:
        lines.append(f"xlade version: {old} -> {new}")
    return lines
