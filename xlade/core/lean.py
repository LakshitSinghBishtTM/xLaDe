"""
xlade.core.lean
~~~~~~~~~~~~~~~

Clean subprocess wrappers for lake and lean.

All public functions return a LeanResult dataclass.
Callers never see raw subprocess.CompletedProcess or exceptions from
missing binaries — those are caught here and surfaced as a failed
LeanResult with a human-readable message.

Passthrough mode (passthrough=True) streams output directly to the
terminal and leaves stdout/stderr as empty strings in the result.
Capture mode (passthrough=False, the default) captures both streams
and populates them in the result.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------


@dataclass
class LeanResult:
    success: bool
    returncode: int = -1
    stdout: str = ""
    stderr: str = ""
    command: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.success


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _require(binary: str) -> LeanResult | None:
    """Return a failed LeanResult if binary is not on PATH, else None."""
    if not shutil.which(binary):
        return LeanResult(
            success=False,
            returncode=-1,
            stdout="",
            stderr=f"{binary} not found on PATH",
            command=[binary],
        )
    return None


def _run(
    cmd: list[str],
    cwd: str | None = None,
    passthrough: bool = False,
    env: dict[str, str] | None = None,
) -> LeanResult:
    """
    Run cmd as a subprocess and return a LeanResult.

    passthrough=True  — output streams directly to terminal; stdout/stderr
                        fields in the result will be empty strings.
    passthrough=False — output is captured and returned in the result.
    env               — extra environment variables, added to this process's own.
    """
    full_env = None if env is None else {**os.environ, **env}
    try:
        if passthrough:
            result = subprocess.run(cmd, cwd=cwd, env=full_env)
            return LeanResult(
                success=result.returncode == 0,
                returncode=result.returncode,
                stdout="",
                stderr="",
                command=cmd,
            )
        else:
            result = subprocess.run(
                cmd,
                cwd=cwd,
                env=full_env,
                capture_output=True,
                text=True,
            )
            return LeanResult(
                success=result.returncode == 0,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
                command=cmd,
            )
    except FileNotFoundError:
        # Binary disappeared between the which() check and the run() call.
        return LeanResult(
            success=False,
            returncode=-1,
            stdout="",
            stderr=f"Binary not found when executing: {' '.join(cmd)}",
            command=cmd,
        )
    except OSError as exc:
        return LeanResult(
            success=False,
            returncode=-1,
            stdout="",
            stderr=f"OS error running {' '.join(cmd)}: {exc}",
            command=cmd,
        )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def run_lake_script(
    script_name: str,
    cwd: str | None = None,
    passthrough: bool = True,
    env: dict[str, str] | None = None,
) -> LeanResult:
    """
    Run `lake script run <script_name>` in the given directory.

    env — extra environment variables, such as ELAN_TOOLCHAIN to pick a toolchain.
    Defaults to passthrough=True so experiment output is visible in the
    terminal during `xlade run`.
    """
    missing = _require("lake")
    if missing is not None:
        return missing
    return _run(["lake", "script", "run", script_name], cwd=cwd, passthrough=passthrough, env=env)


def run_lake_build(
    cwd: str | None = None,
    passthrough: bool = True,
    env: dict[str, str] | None = None,
    targets: list[str] | tuple[str, ...] = (),
) -> LeanResult:
    """
    Run `lake build [targets...]` in the given directory.

    Used for lean-policy experiments and isolated standalone project probes.
    """
    missing = _require("lake")
    if missing is not None:
        return missing
    return _run(["lake", "build", *targets], cwd=cwd, passthrough=passthrough, env=env)


def run_isolated_project_build(
    project_dir: str,
    env: dict[str, str] | None = None,
) -> LeanResult:
    """
    Build a Lean 4 project inside an ephemeral `/tmp` copy so zero bytes (not
    even `.lake/build/` artifacts) are written or mutated in `project_dir`.
    """
    import tempfile

    from xlade.core import audit

    merged_env = dict(os.environ)
    elan_bin = os.path.join(os.environ.get("ELAN_HOME") or os.path.expanduser("~/.elan"), "bin")
    if os.path.isdir(elan_bin) and elan_bin not in merged_env.get("PATH", "").split(os.pathsep):
        merged_env["PATH"] = f"{elan_bin}{os.pathsep}{merged_env.get('PATH', '')}"
    if env:
        merged_env.update(env)

    with tempfile.TemporaryDirectory(prefix="xlade-probe-") as tmp_dir:
        sandbox = os.path.join(tmp_dir, "project")
        shutil.copytree(
            project_dir,
            sandbox,
            symlinks=True,
            ignore=shutil.ignore_patterns(".git", ".lake", ".xlade", "build"),
        )
        pkgs_src = os.path.join(project_dir, ".lake", "packages")
        if os.path.isdir(pkgs_src):
            os.makedirs(os.path.join(sandbox, ".lake"), exist_ok=True)
            os.symlink(pkgs_src, os.path.join(sandbox, ".lake", "packages"))

        result = run_lake_build(cwd=sandbox, passthrough=False, env=merged_env)
        if not result.success:
            return result

        if not audit.discover_modules(sandbox):
            extra_libs = audit._declared_lean_libs(sandbox)
            if extra_libs:
                return run_lake_build(cwd=sandbox, passthrough=False, env=merged_env, targets=tuple(extra_libs))
        return result


def run_lean_file(
    path: str,
    passthrough: bool = False,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
) -> LeanResult:
    """
    Run `lean <path>` and return the result.

    Defaults to capture mode so callers can inspect output (e.g. the
    error-hints tool in tools/errors/).
    """
    missing = _require("lean")
    if missing is not None:
        return missing
    return _run(["lean", path], cwd=cwd, passthrough=passthrough, env=env)


def run_script(
    entry: str,
    cwd: str | None = None,
    passthrough: bool = True,
    env: dict[str, str] | None = None,
) -> LeanResult:
    """
    Run `bash <entry>` as a script-policy experiment.

    entry  — path to the shell script (relative to cwd if cwd is set)
    env    — extra environment variables for the script
    Defaults to passthrough=True so script output is visible live.
    """
    missing = _require("bash")
    if missing is not None:
        return missing
    return _run(["bash", entry], cwd=cwd, passthrough=passthrough, env=env)


def lean_version(passthrough: bool = False) -> LeanResult:
    """
    Run `lean --version` and return the result.

    Useful for doctor checks and run metadata.
    stdout will contain the version string in capture mode.
    """
    missing = _require("lean")
    if missing is not None:
        return missing
    return _run(["lean", "--version"], passthrough=passthrough)


def lake_version(passthrough: bool = False) -> LeanResult:
    """
    Run `lake --version` and return the result.

    Useful for doctor checks and confirming lake is functional
    (not just present on PATH).
    """
    missing = _require("lake")
    if missing is not None:
        return missing
    return _run(["lake", "--version"], passthrough=passthrough)


def elan_toolchain_list(passthrough: bool = False) -> LeanResult:
    """
    Run `elan toolchain list` and return the result.

    stdout will contain one installed toolchain per line in capture mode.
    """
    missing = _require("elan")
    if missing is not None:
        return missing
    return _run(["elan", "toolchain", "list"], passthrough=passthrough)


def elan_install_toolchain(toolchain: str, passthrough: bool = True) -> LeanResult:
    """
    Run `elan toolchain install <toolchain>`.

    Installing a toolchain that is already present is a no-op for elan.
    Defaults to passthrough=True so the download progress is visible.
    """
    missing = _require("elan")
    if missing is not None:
        return missing
    return _run(["elan", "toolchain", "install", toolchain], passthrough=passthrough)
