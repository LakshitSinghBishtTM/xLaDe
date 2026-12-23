"""
xlade.core.environment
~~~~~~~~~~~~~~~~~~~~~~

Captures, compares and restores the Lean environment an experiment runs in.

A snapshot records what the Lean project itself says it needs, not what an
experiment.toml claims: the contents of its ``lean-toolchain`` file, every
dependency revision pinned in ``lake-manifest.json``, and the git revision of
the project checkout. Two snapshots can then be compared to find drift, and
the recorded toolchain can be reinstalled through elan.

Nothing in here modifies a Lean project. Capturing only reads files, and the
only side effect of this module is ``ensure_toolchain``, which asks elan to
install a toolchain.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
from importlib import metadata

from xlade.core import lean

# "leanprover/lean4:v4.29.0-rc8", "v4.32.2" or "leanprover/lean4-nightly:nightly-2026-01-31".
# Channels such as "stable" or "beta" move over time, so they are not pinned.
_PINNED_TOOLCHAIN = re.compile(r"^(?:[\w.\-]+/[\w.\-]+:)?(?:v\d[\w.\-]*|nightly-\d{4}-\d{2}-\d{2})$")

# Files that mark a directory as a Lake project.
_PROJECT_MARKERS = ("lean-toolchain", "lake-manifest.json", "lakefile.lean", "lakefile.toml")

# The build files Lake reads. A change to either changes what gets built.
_LAKEFILES = ("lakefile.lean", "lakefile.toml")

_REV_WIDTH = 12


def is_pinned(toolchain: str | None) -> bool:
    """True if the toolchain names one exact version rather than a moving channel."""
    return bool(toolchain) and _PINNED_TOOLCHAIN.match(toolchain.strip()) is not None


def _is_project(path: str) -> bool:
    return any(os.path.isfile(os.path.join(path, marker)) for marker in _PROJECT_MARKERS)


def is_standalone_lean_dir(target: str | None) -> bool:
    """
    True when `target` names an existing Lean/Lake project directory on disk
    rather than a bare governed experiment identifier inside `experiments/`.
    """
    if not target or not isinstance(target, str) or not os.path.isdir(target) or not _is_project(target):
        return False
    is_bare = os.path.basename(target) == target and target not in (".", "..")
    return not (is_bare and os.path.isfile(os.path.join("experiments", target, "experiment.toml")))


def normalize_target_before_enter(target: str) -> str:
    """Resolve a relative standalone Lean directory to an absolute path before `workspace.enter()`."""
    return os.path.abspath(target) if is_standalone_lean_dir(target) else target


def resolve_standalone_dir(directory: str) -> dict:
    """Wrap an arbitrary Lean 4 directory on disk as a non-invasive standalone target."""
    abs_dir = os.path.abspath(directory)
    base = os.path.basename(abs_dir.rstrip(os.sep)) or abs_dir
    tc = read_project_toolchain(abs_dir)
    return {
        "label": base,
        "project_dir": abs_dir,
        "mode": "standalone",
        "config": {"lean_toolchain": tc} if tc else {},
        "exp_path": abs_dir,
        "is_standalone": True,
    }


def lakefile_defines_script(project_dir: str, script_name: str) -> bool:
    """Return True if `lakefile.lean` in `project_dir` declares `script <script_name>`."""
    lakefile = os.path.join(project_dir, "lakefile.lean")
    if not os.path.isfile(lakefile):
        return False
    try:
        with open(lakefile, encoding="utf-8", errors="replace") as f:
            content = f.read()
    except OSError:
        return False
    return f"script {script_name}" in content or f"script «{script_name}»" in content


def find_project_dir(exp_path: str, config: dict) -> str | None:
    """
    Locate the Lean project an experiment wraps.

    Looks at [setup].project_submodule first, then the experiment directory
    itself, then its immediate subdirectories. Returns None when the
    experiment has no Lean project, or when the submodule is not checked out.
    """
    candidates = []

    setup = config.get("setup")
    if isinstance(setup, dict) and isinstance(setup.get("project_submodule"), str):
        candidates.append(os.path.normpath(setup["project_submodule"]))

    candidates.append(exp_path)

    if os.path.isdir(exp_path):
        for name in sorted(os.listdir(exp_path)):
            candidates.append(os.path.join(exp_path, name))

    for candidate in candidates:
        if os.path.isdir(candidate) and _is_project(candidate):
            return candidate
    return None


def read_project_toolchain(project_dir: str) -> str | None:
    """Return the contents of the project's lean-toolchain file, or None."""
    try:
        with open(os.path.join(project_dir, "lean-toolchain"), encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError, UnicodeDecodeError:
        return None


def read_manifest(project_dir: str) -> dict | None:
    """
    Summarise the project's lake-manifest.json.

    Returns None if there is no manifest. Otherwise returns the sha256 of the
    raw file and one entry per pinned package. An unparsable manifest is still
    hashed, so a change to it is detected, but lists no packages.
    """
    try:
        with open(os.path.join(project_dir, "lake-manifest.json"), "rb") as f:
            raw = f.read()
    except OSError:
        return None

    summary = {"sha256": hashlib.sha256(raw).hexdigest(), "packages": []}

    try:
        data = json.loads(raw)
    except ValueError:
        summary["unreadable"] = True
        return summary

    packages = data.get("packages") if isinstance(data, dict) else None
    if not isinstance(packages, list):
        packages = []
    for package in packages:
        if not isinstance(package, dict):
            continue
        summary["packages"].append(
            {
                "name": package.get("name"),
                "url": package.get("url"),
                "rev": package.get("rev"),
                "input_rev": package.get("inputRev"),
            }
        )
    return summary


def read_lakefiles(project_dir: str) -> dict[str, str]:
    """Return the sha256 of each lakefile the project has, keyed by file name."""
    hashes = {}
    for name in _LAKEFILES:
        try:
            with open(os.path.join(project_dir, name), "rb") as f:
                hashes[name] = hashlib.sha256(f.read()).hexdigest()
        except OSError:
            continue
    return hashes


def read_host() -> dict:
    """Describe this machine. Prebuilt toolchains and Mathlib caches depend on it."""
    libc = " ".join(platform.libc_ver()).strip()
    return {"system": platform.system(), "machine": platform.machine(), "libc": libc}


def _git(project_dir: str, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", project_dir, *args],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except OSError, subprocess.SubprocessError:
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def read_project_revision(project_dir: str) -> tuple[str | None, bool | None]:
    """
    Return (commit, dirty) for the project checkout.

    Only a directory that is itself a git checkout, such as a submodule, has a
    revision of its own. A project that is just a folder inside another
    repository returns (None, None) rather than the parent's commit.
    """
    if not os.path.exists(os.path.join(project_dir, ".git")):
        return None, None

    commit = _git(project_dir, "rev-parse", "HEAD")
    if commit is None:
        return None, None

    status = _git(project_dir, "status", "--porcelain")
    return commit, None if status is None else bool(status)


def _xlade_version() -> str | None:
    try:
        return metadata.version("xlade")
    except metadata.PackageNotFoundError:
        return None


def capture(exp_path: str, config: dict, project_dir: str | None = None) -> dict:
    """
    Record the environment an experiment is about to run in.

    The project is found from the experiment unless project_dir names it, as
    it does for a restored copy.
    """
    declared = config.get("lean_toolchain", "unspecified")
    if project_dir is None:
        project_dir = find_project_dir(exp_path, config)

    project_toolchain = manifest = commit = dirty = None
    lakefiles = {}
    if project_dir is not None:
        project_toolchain = read_project_toolchain(project_dir)
        manifest = read_manifest(project_dir)
        lakefiles = read_lakefiles(project_dir)
        commit, dirty = read_project_revision(project_dir)

    # The project's own file wins: it is what elan and lake actually obey.
    toolchain = project_toolchain or declared

    return {
        "declared_toolchain": declared,
        "project_dir": project_dir,
        "project_toolchain": project_toolchain,
        "toolchain": toolchain,
        "pinned": is_pinned(toolchain),
        "manifest": manifest,
        "lakefiles": lakefiles,
        "project_rev": commit,
        "project_dirty": dirty,
        "host": read_host(),
        "xlade_version": _xlade_version(),
    }


def declared_mismatch(snapshot: dict) -> str | None:
    """
    Describe a disagreement between experiment.toml and the project, or None.

    A channel such as "stable" is not compared, only an exact declared version.
    """
    declared = snapshot.get("declared_toolchain")
    actual = snapshot.get("project_toolchain")
    if actual is None or not is_pinned(declared):
        return None
    if declared.strip() == actual.strip():
        return None
    return f"experiment.toml declares {declared} but the project's lean-toolchain is {actual}"


def _short(rev: str | None) -> str:
    return rev[:_REV_WIDTH] if rev else "none"


def compare(recorded: dict, current: dict, names: tuple[str, str] = ("recorded", "now")) -> list[str]:
    """
    Compare a recorded snapshot against a fresh one.

    Returns one human-readable line per difference; an empty list means the
    environment matches what was recorded. names says how to call the two
    snapshots in those lines.
    """
    drift = []

    if recorded.get("project_dir") and not current.get("project_dir"):
        drift.append("project directory not found (is the submodule checked out?)")

    if recorded.get("toolchain") != current.get("toolchain"):
        drift.append(f"toolchain: {names[0]} {recorded.get('toolchain')}, {names[1]} {current.get('toolchain')}")

    old, new = recorded.get("manifest"), current.get("manifest")
    if (old is None) != (new is None):
        drift.append(
            "lake-manifest.json: " + ("was present, now missing" if new is None else "was missing, now present")
        )
    elif old is not None and old.get("sha256") != new.get("sha256"):
        drift.append("lake-manifest.json: contents changed")
        before = {p.get("name"): p.get("rev") for p in old.get("packages", [])}
        after = {p.get("name"): p.get("rev") for p in new.get("packages", [])}
        for name in sorted(before.keys() | after.keys(), key=str):
            if name not in after:
                drift.append(f"package {name}: removed")
            elif name not in before:
                drift.append(f"package {name}: added at {_short(after[name])}")
            elif before[name] != after[name]:
                drift.append(f"package {name}: {_short(before[name])} -> {_short(after[name])}")

    # Runs recorded before lakefiles were captured have nothing to compare.
    old_lakefiles, new_lakefiles = recorded.get("lakefiles"), current.get("lakefiles")
    if old_lakefiles is not None and new_lakefiles is not None:
        for name in sorted(old_lakefiles.keys() | new_lakefiles.keys()):
            if name not in new_lakefiles:
                drift.append(f"{name}: was present, now missing")
            elif name not in old_lakefiles:
                drift.append(f"{name}: was missing, now present")
            elif old_lakefiles[name] != new_lakefiles[name]:
                drift.append(f"{name}: contents changed")

    if recorded.get("project_rev") != current.get("project_rev"):
        drift.append(f"project revision: {_short(recorded.get('project_rev'))} -> {_short(current.get('project_rev'))}")

    return drift


def host_differences(recorded: dict, current: dict, names: tuple[str, str] = ("recorded", "now")) -> list[str]:
    """
    Describe how this machine differs from the one a run was recorded on.

    This is not drift: rebuilding on another machine is allowed. It is worth a
    warning because prebuilt caches and toolchains are tied to the platform.
    names says how to call the two snapshots in the lines returned.
    """
    old, new = recorded.get("host"), current.get("host")
    if not isinstance(old, dict) or not isinstance(new, dict):
        return []
    return [
        f"{key}: {names[0]} {old.get(key)}, {names[1]} {new.get(key)}"
        for key in ("system", "machine", "libc")
        if old.get(key) != new.get(key)
    ]


def parse_toolchain_list(output: str) -> list[str]:
    """
    Toolchain names from `elan toolchain list`.

    elan prints one name per line, and the line "no installed toolchains" when
    there are none. Older versions add a suffix such as "(default)", so only
    the first word of each line is a name.
    """
    names = []
    for line in output.splitlines():
        line = line.strip()
        if line and not line.lower().startswith("no installed toolchains"):
            names.append(line.split()[0])
    return names


def ensure_toolchain(toolchain: str) -> str:
    """
    Make sure elan has the given toolchain installed.

    Returns one of:
      "present"   already installed
      "installed" installed now
      "no-elan"   elan is not on PATH
      "failed"    elan tried and failed
    """
    listing = lean.elan_toolchain_list()
    if not listing and "not found on PATH" in listing.stderr:
        return "no-elan"

    if listing and toolchain in parse_toolchain_list(listing.stdout):
        return "present"

    return "installed" if lean.elan_install_toolchain(toolchain, passthrough=True) else "failed"
