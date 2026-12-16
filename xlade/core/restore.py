"""
xlade.core.restore
~~~~~~~~~~~~~~~~~~

Recreate a project at a recorded revision, in a directory of its own.

The revision is cloned out of the project checkout, so the checkout itself is
only ever read. A restored copy lives in .xlade/restores/<run-id>/. The source
can also be a git bundle in .xlade/bundles/, which is how a run imported from
another machine brings its project with it.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess

RESTORES_DIR = os.path.join(".xlade", "restores")
BUNDLES_DIR = os.path.join(".xlade", "bundles")

# The variable an experiment script reads to find the project it should build.
PROJECT_DIR_ENV = "XLADE_PROJECT_DIR"

# A full commit id. Anything else, such as an option, is refused before git sees it.
_REVISION = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")

_TIMEOUT = 600


def restore_dir(run_id: str) -> str:
    return os.path.join(RESTORES_DIR, run_id)


def bundle_path(run_id: str) -> str:
    return os.path.join(BUNDLES_DIR, f"{run_id}.bundle")


def source_for(run_id: str, project_dir: str | None) -> str | None:
    """Where a run's project can be restored from: its imported bundle, else the project checkout."""
    bundle = bundle_path(run_id)
    if os.path.isfile(bundle):
        return bundle
    if project_dir and os.path.exists(os.path.join(project_dir, ".git")):
        return project_dir
    return None


def _reason(stderr: str) -> str:
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    return lines[-1] if lines else "git failed"


def _git(*args: str) -> str | None:
    """Run git. Returns None on success, or a one-line reason on failure."""
    try:
        result = subprocess.run(["git", *args], capture_output=True, text=True, timeout=_TIMEOUT)
    except subprocess.TimeoutExpired:
        return "git took too long"
    except OSError:
        return "git could not be run"
    return None if result.returncode == 0 else _reason(result.stderr)


def project_at(source: str, revision: str, dest: str) -> str | None:
    """
    Check out a revision of a git repository or bundle into a fresh directory.

    Anything already at dest is removed first. Returns None on success, or a
    one-line reason on failure.
    """
    if not _REVISION.fullmatch(revision):
        return f"not a commit id: {revision}"

    dest = os.path.abspath(dest)
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(os.path.dirname(dest), exist_ok=True)

    return _git("clone", "--quiet", "--no-checkout", "--", os.path.abspath(source), dest) or _git(
        "-C", dest, "checkout", "--quiet", "--detach", revision
    )


def bundle_head(checkout: str, out: str) -> str | None:
    """
    Write the history up to a checkout's HEAD into a git bundle file.

    A bundle clones like a repository, so it can stand in for the project on
    another machine. Returns None on success, or a one-line reason on failure.
    """
    return _git("-C", os.path.abspath(checkout), "bundle", "create", "--quiet", os.path.abspath(out), "HEAD")
