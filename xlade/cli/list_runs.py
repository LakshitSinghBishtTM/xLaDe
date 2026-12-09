from xlade.cli.exitcodes import ExitCode
from xlade.core import runs

SEP = "-" * 100


def run():
    ids = runs.list_ids()

    if not ids:
        print("  No runs recorded yet.")
        print("  Run an experiment first: xlade run <experiment-id>")
        return ExitCode.OK

    rows = []
    for run_id in ids:
        try:
            record = runs.load(run_id) or {}
        except ValueError:
            rows.append((run_id, "unreadable", "-", "-"))
            continue
        env = record.get("environment") or {}
        revision = env.get("project_rev")
        rows.append(
            (
                run_id,
                str(record.get("experiment_id", "unknown")),
                str(record.get("status", "unknown")),
                str(env.get("toolchain", "unknown")) + (f"  @ {revision[:12]}" if revision else ""),
            )
        )

    col_run = max(len(r[0]) for r in rows)
    col_exp = max(max(len(r[1]) for r in rows), 10)
    col_status = max(max(len(r[2]) for r in rows), 8)

    print()
    print(f"  Runs  ({len(rows)} recorded)")
    print(f"  {SEP}")
    print(f"  {'Run':<{col_run}}  {'Experiment':<{col_exp}}  {'Status':<{col_status}}  Toolchain")
    print(f"  {SEP}")
    for run_id, exp_id, status, toolchain in rows:
        print(f"  {run_id:<{col_run}}  {exp_id:<{col_exp}}  {status:<{col_status}}  {toolchain}")
    print()
    print("  Rebuild with: xlade rebuild <run-id>")
    print()
    return ExitCode.OK
