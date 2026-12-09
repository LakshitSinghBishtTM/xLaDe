"""
xlade.core.runs
~~~~~~~~~~~~~~~

Run records: one JSON file per `xlade run`, kept in .xlade/runs/.

A record holds everything needed to repeat the run later: which experiment,
in which mode, with what outcome, and the environment snapshot captured by
xlade.core.environment. Records are written atomically and never rewritten.
"""

from __future__ import annotations

import json
import os
import re
import time

RUNS_DIR = os.path.join(".xlade", "runs")
SCHEMA = 1

# 20261209-031500, or 20261209-031500-2 when several runs start in one second.
_RUN_ID = re.compile(r"^\d{8}-\d{6}(?:-\d+)?$")


def is_valid_id(run_id: str) -> bool:
    """Run ids become file names, so anything that is not a plain id is refused."""
    return _RUN_ID.match(run_id) is not None


def _path(run_id: str) -> str:
    return os.path.join(RUNS_DIR, f"{run_id}.json")


def new_run_id() -> str:
    base = time.strftime("%Y%m%d-%H%M%S")
    run_id, count = base, 1
    while os.path.exists(_path(run_id)):
        count += 1
        run_id = f"{base}-{count}"
    return run_id


def save(record: dict) -> None:
    """Write a record atomically. Raises OSError if it cannot be written."""
    os.makedirs(RUNS_DIR, exist_ok=True)
    path = _path(record["run_id"])
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"schema": SCHEMA, **record}, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def load(run_id: str) -> dict | None:
    """Return a record, None if there is no such run, or raise ValueError if it is unreadable."""
    if not is_valid_id(run_id):
        raise ValueError(f"not a valid run id: {run_id}")
    try:
        with open(_path(run_id), encoding="utf-8") as f:
            record = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read run record {run_id}: {exc}") from exc
    if not isinstance(record, dict):
        raise ValueError(f"cannot read run record {run_id}: not a JSON object")
    return record


def list_ids() -> list[str]:
    """All recorded run ids, oldest first."""
    if not os.path.isdir(RUNS_DIR):
        return []
    ids = [name[: -len(".json")] for name in os.listdir(RUNS_DIR) if name.endswith(".json")]
    return sorted((run_id for run_id in ids if is_valid_id(run_id)), key=_order)


def _order(run_id: str) -> tuple[str, int]:
    date, time_of_day, *count = run_id.split("-")
    return f"{date}-{time_of_day}", int(count[0]) if count else 1
