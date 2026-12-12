"""Plain helpers shared by test modules. Fixtures live in conftest.py."""

import stat
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent


def write_script(path, body, executable=True):
    """Write a bash script and return its path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/bash\n" + body)
    if executable:
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path
