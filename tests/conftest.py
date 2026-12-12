"""Shared fixtures for the xLaDe test suite.

The suite is split into layers, one folder each, and every test is marked with
the layer it lives in (see the markers in pyproject.toml):

  unit         isolated logic; collaborators faked, no subprocess or network
  integration  real files and scripts, called in-process from Python
  system       the real xlade program (and the experiment scripts) as subprocesses
  static       checks of config, workflow and documentation files

Inside unit/ the folders mirror the source: core/, cli/ and tools/.
"""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
LAYERS = ("unit", "integration", "system", "static")

# What subprocesses see after any fake tools. Deliberately excludes ~/.elan/bin
# and anything else from the developer's own PATH.
SYSTEM_PATH = "/usr/bin:/bin"


def pytest_collection_modifyitems(items):
    """Mark each test with its layer, taken from the folder it lives in."""
    for item in items:
        try:
            layer = item.path.resolve().relative_to(TESTS_DIR).parts[0]
        except ValueError, IndexError:
            continue
        if layer in LAYERS:
            item.add_marker(getattr(pytest.mark, layer))


# --- Isolation -------------------------------------------------------------------


@pytest.fixture(autouse=True)
def isolated_home(monkeypatch, tmp_path):
    """A throwaway HOME for every test.

    xlade reads and writes ~/.xlade (the mode file), and `xlade clean` deletes
    it, so no test may ever see the real one.
    """
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    return home


@pytest.fixture
def tmp_project(monkeypatch, tmp_path):
    """An empty project directory, which is also the current directory."""
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    return project


@pytest.fixture
def initialized_project(tmp_project):
    """A project where `xlade init` has already run."""
    state = tmp_project / ".xlade"
    state.mkdir()
    (state / "experiments.lock").write_text("# Locked experiments\n")
    (state / "last-run").write_text("none\n")
    return tmp_project


@pytest.fixture
def set_mode(isolated_home):
    """Write the global mode file, as `xlade mode <mode>` does."""

    def write(mode):
        (isolated_home / ".xlade").mkdir(exist_ok=True)
        (isolated_home / ".xlade" / "mode").write_text(mode + "\n")

    return write


# --- Experiments -----------------------------------------------------------------


@pytest.fixture
def make_experiment(tmp_project):
    """Create experiments/<directory>/experiment.toml and return the experiment directory.

    Keyword arguments become fields of the descriptor; None leaves a field out.
    Values are written as JSON, which TOML shares for strings, lists and booleans.
    """

    def make(directory, *, type="script-policy", status="active", modes=("experimental",), **fields):
        path = tmp_project / "experiments" / directory
        path.mkdir(parents=True, exist_ok=True)
        descriptor = {
            "id": directory.upper(),
            "name": directory,
            "type": type,
            "status": status,
            "allowed_modes": list(modes),
            "lean_toolchain": "leanprover/lean4:stable",
            **fields,
        }
        text = "".join(f"{key} = {json.dumps(value)}\n" for key, value in descriptor.items() if value is not None)
        (path / "experiment.toml").write_text(text)
        return path

    return make


def write_script(path, body, executable=True):
    """Write a bash script and return its path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/bash\n" + body)
    if executable:
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


# --- Fake tools ------------------------------------------------------------------


class FakeBin:
    """A directory of fake executables (lake, elan, ...) that record how they were called."""

    def __init__(self, path):
        self.path = path

    def add(self, name, body="exit 0"):
        """Install a fake `name`. Every call is logged before `body` (bash) runs."""
        log = self.path / f"{name}.calls"
        write_script(self.path / name, f"printf '%s\\t%s\\n' \"$PWD\" \"$*\" >> '{log}'\n{body}\n")
        return self.path / name

    def calls(self, name):
        """The calls made to `name`, as (working directory, argument string) pairs."""
        log = self.path / f"{name}.calls"
        if not log.exists():
            return []
        return [tuple(line.split("\t", 1)) for line in log.read_text().splitlines()]


@pytest.fixture
def fake_bin(tmp_path):
    path = tmp_path / "fake-bin"
    path.mkdir()
    return FakeBin(path)


@pytest.fixture
def on_path(monkeypatch):
    """Put a directory first on this process's PATH."""

    def put_first(directory):
        monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")

    return put_first


# --- Subprocess CLI --------------------------------------------------------------


class Cli:
    """Runs the real xlade program in a subprocess with a hermetic environment."""

    def __init__(self, project, home):
        self.project = project
        self.home = home

    def env(self, path=None, **extra):
        search = f"{path}:{SYSTEM_PATH}" if path else SYSTEM_PATH
        return {
            "PATH": search,
            "HOME": str(self.home),
            "PYTHONPATH": str(REPO_ROOT),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONIOENCODING": "utf-8",
            **extra,
        }

    def run(self, *args, cwd=None, path=None, env=None):
        """`python -m xlade.cli.main <args>` in cwd (default: the project)."""
        return self.invoke([sys.executable, "-m", "xlade.cli.main", *args], cwd=cwd, path=path, env=env)

    def invoke(self, command, cwd=None, path=None, env=None):
        return subprocess.run(
            [str(part) for part in command],
            cwd=cwd or self.project,
            capture_output=True,
            text=True,
            env={**self.env(path=path), **(env or {})},
            timeout=120,
            check=False,
        )


@pytest.fixture
def cli(tmp_project, isolated_home):
    return Cli(tmp_project, isolated_home)


# --- Legacy fixtures -------------------------------------------------------------
# Used only by the old tests directly in tests/. Removed once those are migrated.


@pytest.fixture
def fake_home(monkeypatch, tmp_path):
    """Redirects ~/.xlade/ to a temp dir so tests don't touch real home."""
    fake = tmp_path / "home"
    fake.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(fake))
    monkeypatch.setattr(
        os.path,
        "expanduser",
        lambda p: str(fake) if p == "~" else os.path.join(str(fake), p[2:]),
    )
    return fake


@pytest.fixture
def experiments_dir(tmp_project):
    """Creates a minimal experiments/ directory with one valid experiment."""
    exp_dir = tmp_project / "experiments" / "EXP-001"
    exp_dir.mkdir(parents=True)
    (exp_dir / "experiment.toml").write_text(
        'id = "EXP-001"\n'
        'name = "Test Experiment"\n'
        'type = "script-policy"\n'
        'status = "active"\n'
        'allowed_modes = ["experimental"]\n'
        'lean_toolchain = "leanprover/lean4:stable"\n'
        'entry = "policy.lean"\n'
        'description = "A test experiment."\n'
    )
    return tmp_project
