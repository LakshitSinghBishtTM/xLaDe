"""
xlade.core.metrics
~~~~~~~~~~~~~~~~~~

The run history in .xlade/metrics.json: a JSON array with one entry per run.

The history is the one piece of state that cannot be regenerated, so it is
never discarded silently:

  - writes are atomic, so a crash cannot leave a half-written file;
  - a file that is not valid history is moved aside, not overwritten;
  - a file that cannot be read at all is left exactly as it is.
"""

from __future__ import annotations

import json
import os
import time

from xlade.core import atomic

METRICS_PATH = os.path.join(".xlade", "metrics.json")


def append(entry: dict) -> bool:
    """Add one entry to the history. Returns False, after warning, if it could not be recorded."""
    entries = _load()
    if entries is None:
        return False

    entries.append(entry)
    try:
        atomic.write_text(METRICS_PATH, json.dumps(entries, indent=2) + "\n")
    except OSError as e:
        print(f"  [warn]  Could not write {METRICS_PATH}: {e}")
        return False
    return True


def _load() -> list | None:
    """Existing entries ([] if there are none), or None if the file must be left alone."""
    try:
        with open(METRICS_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    except OSError as e:
        print(f"  [warn]  Cannot read {METRICS_PATH}: {e}")
        print("          Run history was left untouched; this run is not in it.")
        return None
    except ValueError:
        return _set_aside("it is not valid JSON")

    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        return _set_aside("it is not a list of runs")
    return data


def _set_aside(reason: str) -> list | None:
    """Move an unusable history out of the way so a fresh one can start. None if that fails."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target, count = f"{METRICS_PATH}.corrupt-{stamp}", 1
    while os.path.exists(target):
        count += 1
        target = f"{METRICS_PATH}.corrupt-{stamp}-{count}"

    try:
        os.replace(METRICS_PATH, target)
    except OSError as e:
        print(f"  [warn]  {METRICS_PATH} is unusable ({reason}) and could not be set aside: {e}")
        print("          Run history was left untouched; this run is not in it.")
        return None

    print(f"  [warn]  {METRICS_PATH} was unusable ({reason}).")
    print(f"          Saved as {target} and started a new history.")
    return []
