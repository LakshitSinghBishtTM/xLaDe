"""
xlade.core.workspace
~~~~~~~~~~~~~~~~~~~~

Finding the workspace from a subdirectory, the way git finds a repository.

`xlade init` creates .xlade/ in a project root, and every command expects to
run from there. enter() looks for that root in the current directory and then
in each parent, and moves into it, so commands also work from deeper folders.
"""

from __future__ import annotations

import os

STATE_DIR = ".xlade"

# init writes this file. The global ~/.xlade holds only `mode`, so requiring it
# keeps a workspace search from mistaking the home directory's state for a project.
MARKER = "experiments.lock"


def find_root(start: str | None = None) -> str | None:
    """
    Return the workspace root for start (default: the current directory), or None.

    The starting directory counts if it has any .xlade/, as it always has.
    Parent directories only count if they have an initialised workspace.
    """
    here = os.path.abspath(start or os.getcwd())

    if os.path.isdir(os.path.join(here, STATE_DIR)):
        return here

    while True:
        parent = os.path.dirname(here)
        if parent == here:
            return None
        here = parent
        if os.path.isfile(os.path.join(here, STATE_DIR, MARKER)):
            return here


def enter() -> str | None:
    """Move into the workspace root if there is one above us. Returns the root, or None."""
    root = find_root()
    if root is None or root == os.path.realpath(os.getcwd()):
        return root

    try:
        os.chdir(root)
    except OSError:
        return None

    print(f"  [info]   Using workspace: {root}")
    return root
