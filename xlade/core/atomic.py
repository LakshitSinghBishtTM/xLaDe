"""
xlade.core.atomic
~~~~~~~~~~~~~~~~~

Crash-safe file writes.

A plain open(path, "w") truncates the file first, so a crash or a full disk
halfway through leaves it empty or half-written. write_text writes a sibling
file, flushes it to disk, then renames it over the target. Readers see either
the old contents or the new ones, never a mixture.
"""

from __future__ import annotations

import os


def write_text(path: str, text: str) -> None:
    """Replace path with text atomically. Raises OSError; the old file is left intact on failure."""
    tmp = f"{path}.{os.getpid()}.part"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
