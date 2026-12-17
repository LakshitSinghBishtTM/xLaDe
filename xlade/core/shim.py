"""
xlade.core.shim
~~~~~~~~~~~~~~~

Non-invasive external compiler option shims via Ephemeral Virtual Sysroots.

Lake resolves its Lean compiler binary relative to its own executable path
(`/proc/self/exe` -> `<sysroot>/bin/lean`) and keys build-trace caches on
`LEAN_GITHASH`. As a result, setting `LEAN=...` or prepending to `PATH` alone
cannot pass external `-D` flags into `lake build` without editing the project's
`lakefile.lean` or `lakefile.toml`.

To preserve strict project non-interference (Theorem 8 in `XladeSpec.lean`),
`virtual_sysroot_env` materializes an ephemeral directory in `/tmp` that:
  1. Symlinks library and shared directories from the real toolchain sysroot;
  2. Places a non-symlinked `bin/lake` copy alongside a wrapper `bin/lean` that
     injects `-Dweak.<option>=<value>` flags for compilation calls while passing
     metadata queries (`--version`, `--print-*`, `--githash`) straight through;
  3. Directs `elan` to the virtual sysroot via `ELAN_TOOLCHAIN=<vroot>` and
     salts `LEAN_GITHASH` with a short digest of the active flags so Lake
     re-elaborates affected targets deterministically without touching `.lake`
     dependency checkouts or modifying a single file in the target project.
"""

from __future__ import annotations

import hashlib
import os
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager

# Catalog of named, non-invasive compatibility shims using Lean's `weak.` option
# namespace (ignored cleanly on versions where an option does not exist).
SHIM_CATALOG: dict[str, dict[str, object]] = {
    "warning-as-error-off": {
        "description": "Disable warning-as-error escalation for deprecations",
        "flags": ("-Dweak.warningAsError=false",),
    },
    "heartbeat-400k": {
        "description": "Double elaboration heartbeat budget (400,000)",
        "flags": ("-DmaxHeartbeats=400000",),
    },
    "heartbeat-800k": {
        "description": "Quadruple elaboration heartbeat budget (800,000)",
        "flags": ("-DmaxHeartbeats=800000",),
    },
    "recdepth-4096": {
        "description": "Expand maximum elaborator recursion depth (4,096)",
        "flags": ("-DmaxRecDepth=4096",),
    },
    "backward-defeq": {
        "description": "Enable backward-compatible definitional equality flags",
        "flags": (
            "-Dweak.backward.isDefEq.lazyWhnfCore=true",
            "-Dweak.backward.whnf.reducibleClassField=true",
        ),
    },
    "backward-whnf": {
        "description": "Enable backward-compatible WHNF & instance synthesis flags",
        "flags": (
            "-Dweak.backward.whnf.reducibleClassField=true",
            "-Dweak.backward.synthInstance.canonInstances=false",
        ),
    },
    "backward-syntax": {
        "description": "Relax legacy constructor/elaborator compatibility flags",
        "flags": (
            "-Dweak.backward.linearNoConfusionType=false",
            "-Dweak.warningAsError=false",
        ),
    },
    "combo-compat": {
        "description": "Combined compatibility overlay (backward flags + 800k heartbeats)",
        "flags": (
            "-Dweak.warningAsError=false",
            "-DmaxHeartbeats=800000",
            "-DmaxRecDepth=4096",
            "-Dweak.backward.isDefEq.lazyWhnfCore=true",
            "-Dweak.backward.whnf.reducibleClassField=true",
            "-Dweak.backward.synthInstance.canonInstances=false",
        ),
    },
}

_FLAG_RE = ("-D",)


def flags_for_shims(shim_names: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """Deduplicate and return the ordered compiler flags for one or more shim IDs."""
    collected: list[str] = []
    for name in shim_names:
        spec = SHIM_CATALOG.get(name)
        if spec is None:
            raise ValueError(f"unknown shim: {name}")
        for flag in spec["flags"]:
            if flag not in collected:
                collected.append(flag)
    return tuple(collected)


def resolve_toolchain_info(toolchain: str) -> tuple[str, str, str] | None:
    """
    Resolve `(real_lean_path, sysroot_dir, githash)` for an installed `elan` toolchain.

    Returns `None` if `elan` cannot resolve the toolchain.
    """
    env = dict(os.environ)
    elan_bin = os.path.join(os.environ.get("ELAN_HOME") or os.path.expanduser("~/.elan"), "bin")
    if os.path.isdir(elan_bin) and elan_bin not in env.get("PATH", "").split(os.pathsep):
        env["PATH"] = f"{elan_bin}{os.pathsep}{env.get('PATH', '')}"
    env["ELAN_TOOLCHAIN"] = toolchain

    elan_exe = shutil.which("elan", path=env.get("PATH"))
    if elan_exe is None:
        return None

    try:
        real_lean = subprocess.check_output(
            [elan_exe, "which", "lean"],
            text=True,
            env=env,
            stderr=subprocess.DEVNULL,
            timeout=30,
        ).strip()
        sysroot = subprocess.check_output(
            [real_lean, "--print-prefix"],
            text=True,
            env=env,
            stderr=subprocess.DEVNULL,
            timeout=30,
        ).strip()
        githash = subprocess.check_output(
            [real_lean, "--githash"],
            text=True,
            env=env,
            stderr=subprocess.DEVNULL,
            timeout=30,
        ).strip()
    except OSError, subprocess.SubprocessError:
        return None

    if not (real_lean and os.path.isdir(sysroot) and githash):
        return None
    return real_lean, sysroot, githash


def _validate_flags(flags: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    clean: list[str] = []
    for flag in flags:
        if not isinstance(flag, str) or not flag.startswith(_FLAG_RE) or any(ch.isspace() for ch in flag):
            raise ValueError(f"unsafe or unsupported compiler shim flag: {flag!r}")
        clean.append(flag)
    return tuple(clean)


@contextmanager
def virtual_sysroot_env(
    toolchain: str,
    lean_flags: tuple[str, ...] | list[str],
) -> Iterator[dict[str, str] | None]:
    """
    Context manager creating an Ephemeral Virtual Sysroot Overlay for `toolchain`
    with `lean_flags` injected into every `lean` compilation call.

    Yields environment variables `{'ELAN_TOOLCHAIN': <vroot>, 'LEAN_GITHASH': ...}`,
    or `None` if `toolchain` cannot be resolved via `elan`.
    """
    validated = _validate_flags(lean_flags)
    if not validated:
        yield {"ELAN_TOOLCHAIN": toolchain}
        return

    resolved = resolve_toolchain_info(toolchain)
    if resolved is None:
        yield None
        return
    real_lean, sysroot, githash = resolved

    flag_digest = hashlib.sha256("\n".join(validated).encode("utf-8")).hexdigest()[:10]
    quoted_lean = shlex.quote(real_lean)
    quoted_flags = " ".join(shlex.quote(flag) for flag in validated)

    wrapper_script = (
        "#!/bin/sh\n"
        'for arg in "$@"; do\n'
        '  case "$arg" in\n'
        f'    --version|--print-*|--githash|-v|--help|-h) exec {quoted_lean} "$@" ;;\n'
        "  esac\n"
        "done\n"
        f'exec {quoted_lean} {quoted_flags} "$@"\n'
    )

    with tempfile.TemporaryDirectory(prefix="xlade-vsysroot-") as tmp_dir:
        vroot = os.path.join(tmp_dir, "sysroot")
        vbin = os.path.join(vroot, "bin")
        os.makedirs(vbin, exist_ok=True)

        for entry in os.listdir(sysroot):
            if entry != "bin":
                os.symlink(os.path.join(sysroot, entry), os.path.join(vroot, entry))

        src_bin = os.path.join(sysroot, "bin")
        for bname in os.listdir(src_bin):
            if bname == "lean":
                continue
            src_path = os.path.join(src_bin, bname)
            dst_path = os.path.join(vbin, bname)
            if bname == "lake":
                # Lake inspects /proc/self/exe to locate its sysroot, so it must
                # be a distinct directory entry (hardlink if possible, else copy).
                try:
                    os.link(src_path, dst_path)
                except OSError:
                    shutil.copy2(src_path, dst_path)
            else:
                os.symlink(src_path, dst_path)

        lean_wrapper = os.path.join(vbin, "lean")
        with open(lean_wrapper, "w", encoding="utf-8") as f:
            f.write(wrapper_script)
        os.chmod(lean_wrapper, 0o755)

        yield {
            "ELAN_TOOLCHAIN": vroot,
            "LEAN_GITHASH": f"{githash}-xlade-{flag_digest}",
        }
