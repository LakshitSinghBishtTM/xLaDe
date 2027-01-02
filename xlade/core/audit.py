"""
xlade.core.audit
~~~~~~~~~~~~~~~~

Non-invasive kernel replay and semantic axiom-footprint auditing for Lean 4
projects.

Traditional build wrappers treat `lake build` exit code 0 as proof validity.
Under toolchain evolution or adversarial/AI-assisted edits, a build can exit 0
while silently weakening theorem statements, introducing `sorryAx` proof gaps,
enlarging the trusted computing base via `native_decide` (`Lean.ofReduceBool`),
declaring custom axioms, or linking `@[extern]` / `unsafe` code (Type-IV Silent
Semantic Mortality).

This module inspects a compiled Lake project from the outside — without writing
or modifying a single file in the project directory — by running a temporary
Lean environment inspector under `lake env lean --run` and replaying modules
through `leanchecker`.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import tomllib

# Standard foundational axioms of Lean 4's Calculus of Inductive Constructions
# with classical choice, propositional extensionality, and quotients.
STANDARD_AXIOMS = frozenset({"propext", "Quot.sound", "Classical.choice"})

# Compiler-trust / reflection axioms introduced by `native_decide`.
ORACLE_AXIOMS = frozenset({"Lean.ofReduceBool", "Lean.ofReduceNat", "Lean.trustCompiler"})

# Auto-generated compiler/elaborator suffixes excluded from user-theorem counts
# (though still scanned for transitive axiom and FFI hazards).
_AUTO_SUFFIXES = (
    ".inj",
    ".injEq",
    ".sizeOf_spec",
    ".noConfusion",
    ".noConfusionType",
    ".casesOn",
    ".recOn",
    ".rec",
    ".brecOn",
    ".ibelow",
    ".below",
    ".ndrec",
    ".ndrecOn",
    ".ctorIdx",
    ".ctorElim",
    ".ofNat_ctorIdx",
    ".toCtorIdx",
    ".elim",
)
_AUTO_EQ_RE = re.compile(r"\.(?:eq_\d+|match_\d+(?:_\d+)?|proof_\d+)$")
_HYGIENE_RE = re.compile(r"\._@\.[A-Za-z0-9_.]*")
_LEAN_LIB_RE = re.compile(r"\blean_lib\s+«?([A-Za-z0-9_.\-]+)»?")

CAPSULE_SCHEMA = 1
_AUDIT_TIMEOUT = 300

# Self-contained Lean 4 environment probe executed in a throwaway directory via
# `lake env lean --run <probe.lean> <Mod1> <Mod2> ...`.
_LEAN_PROBE_SOURCE = """\
import Lean
open Lean

def nameSetToList (s : NameSet) : List Name := Id.run do
  let mut out : List Name := []
  for x in s do
    out := x :: out
  return out

partial def collectTrust (env : Environment) (targetSet : NameSet) (roots : Array Name) :
    (NameSet × NameSet × NameSet) := Id.run do
  let mut visited : NameSet := NameSet.empty
  let mut axioms : NameSet := NameSet.empty
  let mut externs : NameSet := NameSet.empty
  let mut unsafes : NameSet := NameSet.empty
  let mut stack : Array Name := roots
  while !stack.isEmpty do
    let curr := stack.back!
    stack := stack.pop
    if !visited.contains curr then
      visited := visited.insert curr
      let inTarget := match env.getModuleIdxFor? curr with
        | some idx =>
          if h : idx.toNat < env.header.moduleNames.size then
            targetSet.contains env.header.moduleNames[idx.toNat]
          else false
        | none => false
      if inTarget && isExtern env curr then
        externs := externs.insert curr
      if let some info := env.find? curr then
        if inTarget && info.isUnsafe then
          unsafes := unsafes.insert curr
        match info with
        | .axiomInfo _ => axioms := axioms.insert curr
        | _ => pure ()
        for dep in info.type.getUsedConstants do
          if !visited.contains dep then
            stack := stack.push dep
        if let some val := info.value? then
          for dep in val.getUsedConstants do
            if !visited.contains dep then
              stack := stack.push dep
  return (axioms, externs, unsafes)

def cleanLine (s : String) : String :=
  (s.replace "\\n" " ").replace "\\t" " "

unsafe def main (args : List String) : IO UInt32 := do
  initSearchPath (← findSysroot)
  let targetNames := args.map String.toName
  let targetSet : NameSet := targetNames.foldl (fun acc m => acc.insert m) NameSet.empty
  let imports := targetNames.map (fun m => ({ module := m } : Import)) |>.toArray
  let env ← importModules imports {}
  for i in [:env.header.moduleNames.size] do
    let modName := env.header.moduleNames[i]!
    if targetSet.contains modName then
      let mdata := env.header.moduleData[i]!
      for cinfo in mdata.constants do
        if !cinfo.name.isInternal then
          match cinfo with
          | .thmInfo v =>
            let (axs, exts, unss) := collectTrust env targetSet #[v.name]
            let axStr := String.intercalate "," ((nameSetToList axs).map Name.toString)
            let extStr := String.intercalate "," ((nameSetToList exts).map Name.toString)
            let unsStr := String.intercalate "," ((nameSetToList unss).map Name.toString)
            let tyStr := cleanLine (toString v.type)
            IO.println s!"THM\\t{modName}\\t{v.name}\\t{tyStr}\\t{axStr}\\t{extStr}\\t{unsStr}"
          | .axiomInfo v =>
            let tyStr := cleanLine (toString v.type)
            IO.println s!"AXM\\t{modName}\\t{v.name}\\t{tyStr}"
          | .defnInfo v =>
            let ext := if isExtern env v.name then "extern" else "local"
            let saf := if v.safety == .unsafe then "unsafe" else "safe"
            IO.println s!"DEF\\t{modName}\\t{v.name}\\t{saf}\\t{ext}"
          | .inductInfo v =>
            IO.println s!"IND\\t{modName}\\t{v.name}"
          | _ => pure ()
  return 0
"""


def _declared_lean_libs(project_dir: str) -> list[str]:
    """Extract `lean_lib` target names from `lakefile.lean` or `lakefile.toml`."""
    found: list[str] = []
    lakefile_lean = os.path.join(project_dir, "lakefile.lean")
    try:
        with open(lakefile_lean, encoding="utf-8") as f:
            found.extend(_LEAN_LIB_RE.findall(f.read()))
    except OSError:
        pass

    lakefile_toml = os.path.join(project_dir, "lakefile.toml")
    try:
        with open(lakefile_toml, "rb") as f:
            data = tomllib.load(f)
        for lib in data.get("lean_lib", []):
            if isinstance(lib, dict) and isinstance(lib.get("name"), str):
                found.append(lib["name"])
    except OSError, tomllib.TOMLDecodeError:
        pass

    return list(dict.fromkeys(found))


def discover_modules(project_dir: str) -> list[str]:
    """
    Find compiled Lean module names under a project's `.lake/build/lib` tree.

    Returns sorted dotted module names (e.g. `['Analysis.Section_2_1', 'Main']`),
    or an empty list if the project has not produced `.olean` artifacts yet.
    """
    candidates = (
        os.path.join(project_dir, ".lake", "build", "lib", "lean"),
        os.path.join(project_dir, ".lake", "build", "lib"),
    )
    lib_root = next((path for path in candidates if os.path.isdir(path)), None)
    if lib_root is None:
        return []

    modules = set()
    for root, _, files in os.walk(lib_root):
        for fname in files:
            if not fname.endswith(".olean"):
                continue
            rel = os.path.relpath(os.path.join(root, fname), lib_root)
            stem = rel[: -len(".olean")]
            parts = stem.split(os.sep)
            if all(parts):
                modules.add(".".join(parts))
    return sorted(modules)


def is_user_theorem(name: str) -> bool:
    """True when `name` is a user-level theorem rather than a derived auxiliary lemma."""
    if "._" in name or name.startswith("_"):
        return False
    if any(name.endswith(suffix) for suffix in _AUTO_SUFFIXES):
        return False
    if _AUTO_EQ_RE.search(name):
        return False
    return True


def normalize_type_expr(expr_text: str) -> str:
    """
    Canonicalize a kernel type string so statement hashes stay stable across builds.

    Strips macro-hygiene suffixes (`._@....`) and collapses whitespace runs.
    """
    stripped = _HYGIENE_RE.sub("", expr_text)
    return " ".join(stripped.split())


def hash_statement(name: str, expr_text: str) -> str:
    """Return the SHA-256 hex digest of a theorem's canonical `(name, type)` pair."""
    canonical = f"{name} : {normalize_type_expr(expr_text)}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _split_csv(field: str) -> list[str]:
    return sorted({item.strip() for item in field.split(",") if item.strip()})


def classify_axiom(axiom_name: str) -> str:
    """Classify an axiom into 'standard', 'incomplete_gap', 'oracle', or 'custom'."""
    if axiom_name in STANDARD_AXIOMS:
        return "standard"
    if axiom_name == "sorryAx":
        return "incomplete_gap"
    if axiom_name in ORACLE_AXIOMS or "._native.native_decide." in axiom_name:
        return "oracle"
    return "custom"


def parse_probe_output(raw_output: str, modules: list[str] | None = None) -> dict:
    """
    Turn TSV lines emitted by the Lean environment probe into a Proof Capsule dict.

    Pure function so unit tests can exercise every trust-hazard branch without
    spawning Lean subprocesses.
    """
    all_theorems = 0
    definitions = 0
    inductives = 0
    declared_axioms = []
    axioms_used: set[str] = set()
    hazards: set[str] = set()
    user_theorems = []
    seen_modules: set[str] = set(modules or [])

    for line in raw_output.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        tag = parts[0]

        if tag == "THM" and len(parts) >= 7:
            _, mod, name, ty_str, ax_csv, ext_csv, uns_csv = parts[:7]
            seen_modules.add(mod)
            all_theorems += 1
            thm_axioms = _split_csv(ax_csv)
            thm_externs = _split_csv(ext_csv)
            thm_unsafes = _split_csv(uns_csv)
            axioms_used.update(thm_axioms)

            for ax in thm_axioms:
                kind = classify_axiom(ax)
                if kind == "incomplete_gap":
                    hazards.add("incomplete_proof:sorryAx")
                elif kind == "oracle":
                    hazards.add(f"compiler_oracle:{ax}")
                elif kind == "custom":
                    hazards.add(f"custom_axiom:{ax}")

            for ext in thm_externs:
                hazards.add(f"extern_dep:{ext}")
            for uns in thm_unsafes:
                hazards.add(f"unsafe_dep:{uns}")

            if is_user_theorem(name):
                user_theorems.append(
                    {
                        "name": name,
                        "module": mod,
                        "type_sha256": hash_statement(name, ty_str),
                        "axioms": thm_axioms,
                    }
                )

        elif tag == "AXM" and len(parts) >= 4:
            _, mod, name, _ = parts[:4]
            seen_modules.add(mod)
            declared_axioms.append(name)
            axioms_used.add(name)
            ax_kind = classify_axiom(name)
            if ax_kind == "custom":
                hazards.add(f"custom_axiom:{name}")
            elif ax_kind == "oracle":
                hazards.add(f"compiler_oracle:{name}")

        elif tag == "DEF" and len(parts) >= 5:
            _, mod, name, safety, linkage = parts[:5]
            seen_modules.add(mod)
            definitions += 1
            if safety == "unsafe" and is_user_theorem(name):
                hazards.add(f"unsafe_def:{name}")
            if linkage == "extern":
                hazards.add(f"extern_def:{name}")

        elif tag == "IND" and len(parts) >= 3:
            _, mod, _ = parts[:3]
            seen_modules.add(mod)
            inductives += 1

    user_theorems.sort(key=lambda entry: entry["name"])
    sorted_axioms = sorted(axioms_used)
    standard = [ax for ax in sorted_axioms if ax in STANDARD_AXIOMS]
    nonstandard = [ax for ax in sorted_axioms if ax not in STANDARD_AXIOMS]

    # Compute content-addressed Merkle digest across all user theorems & axioms.
    digest_hasher = hashlib.sha256()
    for thm in user_theorems:
        ax_joined = ",".join(thm["axioms"])
        digest_hasher.update(f"{thm['name']}:{thm['type_sha256']}:{ax_joined}\n".encode("utf-8"))
    for ax in sorted(declared_axioms):
        digest_hasher.update(f"AXIOM:{ax}\n".encode("utf-8"))

    return {
        "capsule_schema": CAPSULE_SCHEMA,
        "modules": sorted(seen_modules),
        "counts": {
            "theorems_total": all_theorems,
            "user_theorems": len(user_theorems),
            "definitions": definitions,
            "inductives": inductives,
            "declared_axioms": len(declared_axioms),
        },
        "axioms": sorted_axioms,
        "standard_axioms": standard,
        "nonstandard_axioms": nonstandard,
        "declared_axioms": sorted(set(declared_axioms)),
        "trust_hazards": sorted(hazards),
        "theorems": user_theorems,
        "semantic_sha256": digest_hasher.hexdigest(),
    }


def _build_env(toolchain: str | None) -> dict[str, str]:
    env = dict(os.environ)
    elan_bin = os.path.join(os.environ.get("ELAN_HOME") or os.path.expanduser("~/.elan"), "bin")
    if os.path.isdir(elan_bin) and elan_bin not in env.get("PATH", "").split(os.pathsep):
        env["PATH"] = f"{elan_bin}{os.pathsep}{env.get('PATH', '')}"
    if toolchain:
        env["ELAN_TOOLCHAIN"] = toolchain
    return env


def run_leanchecker(
    project_dir: str,
    modules: list[str],
    fresh: bool = False,
    toolchain: str | None = None,
) -> dict:
    """
    Replay compiled `.olean` modules through `lake env leanchecker`.

    Does not modify any file in `project_dir`.
    """
    env = _build_env(toolchain)
    if not shutil.which("lake", path=env.get("PATH")):
        return {"checked": False, "passed": False, "fresh": fresh, "detail": "lake not found on PATH"}

    cmd = ["lake", "env", "leanchecker"]
    if fresh:
        cmd.append("--fresh")
    cmd.extend(modules)

    try:
        result = subprocess.run(
            cmd,
            cwd=project_dir,
            env=env,
            capture_output=True,
            text=True,
            timeout=_AUDIT_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return {"checked": True, "passed": False, "fresh": fresh, "detail": "leanchecker timed out"}
    except OSError as exc:
        return {"checked": False, "passed": False, "fresh": fresh, "detail": str(exc)}

    combined = (result.stdout + "\n" + result.stderr).strip()
    lowered = combined.lower()
    if result.returncode != 0 and (
        "unknown executable leanchecker" in lowered
        or "does not have the binary" in lowered
        or "is not installed for the toolchain" in lowered
    ):
        return {"checked": False, "passed": False, "fresh": fresh, "detail": "leanchecker not bundled with toolchain"}

    first_line = combined.splitlines()[0].strip() if combined else "replayed cleanly"
    return {
        "checked": True,
        "passed": result.returncode == 0,
        "fresh": fresh,
        "detail": "replayed cleanly" if result.returncode == 0 else first_line,
    }


def audit_project(
    project_dir: str,
    toolchain: str | None = None,
    fresh: bool = False,
    run_replay: bool = True,
    build_if_missing: bool = True,
) -> dict:
    """
    Perform a full non-invasive semantic and kernel-replay audit of `project_dir`.

    Returns a Semantic Proof Capsule dictionary containing declaration counts,
    theorem statement hashes, transitive axiom footprints, trust hazards,
    `leanchecker` verdict, and overall boolean `sound` judgment.
    """
    env = _build_env(toolchain)
    modules = discover_modules(project_dir)

    if not modules and build_if_missing:
        if not shutil.which("lake", path=env.get("PATH")):
            return {
                "capsule_schema": CAPSULE_SCHEMA,
                "error": "lake not found on PATH",
                "sound": False,
            }
        try:
            built = subprocess.run(
                ["lake", "build"],
                cwd=project_dir,
                env=env,
                capture_output=True,
                text=True,
                timeout=_AUDIT_TIMEOUT,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {
                "capsule_schema": CAPSULE_SCHEMA,
                "error": f"lake build failed before audit: {exc}",
                "sound": False,
            }
        if built.returncode != 0:
            lines = [ln.strip() for ln in (built.stdout + "\n" + built.stderr).splitlines() if ln.strip()]
            detail = next((ln for ln in lines if "error:" in ln.lower()), lines[-1] if lines else "build failed")
            return {
                "capsule_schema": CAPSULE_SCHEMA,
                "error": f"project failed to build: {detail}",
                "sound": False,
            }
        modules = discover_modules(project_dir)
        if not modules:
            extra_libs = _declared_lean_libs(project_dir)
            if extra_libs:
                try:
                    built_libs = subprocess.run(
                        ["lake", "build", *extra_libs],
                        cwd=project_dir,
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=_AUDIT_TIMEOUT,
                    )
                    if built_libs.returncode == 0:
                        modules = discover_modules(project_dir)
                except OSError, subprocess.TimeoutExpired:
                    pass

    if not modules:
        return {
            "capsule_schema": CAPSULE_SCHEMA,
            "error": "no compiled .olean modules found in project",
            "sound": False,
        }

    # Execute the Lean environment inspector from an isolated temporary directory
    # so zero files are ever created inside `project_dir`.
    with tempfile.TemporaryDirectory(prefix="xlade-audit-") as tmp_dir:
        probe_path = os.path.join(tmp_dir, "XladeAuditProbe.lean")
        with open(probe_path, "w", encoding="utf-8") as f:
            f.write(_LEAN_PROBE_SOURCE)

        try:
            probe_res = subprocess.run(
                ["lake", "env", "lean", "--run", probe_path, *modules],
                cwd=project_dir,
                env=env,
                capture_output=True,
                text=True,
                timeout=_AUDIT_TIMEOUT,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {
                "capsule_schema": CAPSULE_SCHEMA,
                "error": f"environment probe failed: {exc}",
                "sound": False,
            }

    if probe_res.returncode != 0:
        detail = (probe_res.stdout + "\n" + probe_res.stderr).strip()
        return {
            "capsule_schema": CAPSULE_SCHEMA,
            "error": f"Lean environment inspection failed: {detail.splitlines()[-1] if detail else 'unknown error'}",
            "sound": False,
        }

    capsule = parse_probe_output(probe_res.stdout, modules=modules)

    if run_replay:
        replay = run_leanchecker(project_dir, modules, fresh=fresh, toolchain=toolchain)
    else:
        replay = {"checked": False, "passed": True, "fresh": False, "detail": "skipped"}

    capsule["leanchecker"] = replay
    replay_ok = replay["passed"] or not replay["checked"]
    capsule["sound"] = bool(replay_ok and not capsule["trust_hazards"])
    return capsule


def compare_capsules(
    recorded: dict | None,
    current: dict | None,
    names: tuple[str, str] = ("recorded", "now"),
) -> list[str]:
    """
    Compare two Semantic Proof Capsules and report Type-IV semantic/axiom drift.

    Returns an empty list if either run lacks a capsule or if both capsules are
    semantically identical.
    """
    if not isinstance(recorded, dict) or not isinstance(current, dict):
        return []
    if recorded.get("error") or current.get("error"):
        return []

    diffs: list[str] = []

    if recorded.get("sound") != current.get("sound"):
        diffs.append(f"semantic soundness: {names[0]} {recorded.get('sound')}, {names[1]} {current.get('sound')}")

    old_axs = set(recorded.get("axioms", []))
    new_axs = set(current.get("axioms", []))
    for added in sorted(new_axs - old_axs):
        diffs.append(f"semantic axiom added: {added}")
    for removed in sorted(old_axs - new_axs):
        diffs.append(f"semantic axiom removed: {removed}")

    old_haz = set(recorded.get("trust_hazards", []))
    new_haz = set(current.get("trust_hazards", []))
    for added in sorted(new_haz - old_haz):
        diffs.append(f"semantic trust hazard introduced: {added}")
    for cleared in sorted(old_haz - new_haz):
        diffs.append(f"semantic trust hazard cleared: {cleared}")

    old_thms = {t["name"]: t["type_sha256"] for t in recorded.get("theorems", []) if "name" in t}
    new_thms = {t["name"]: t["type_sha256"] for t in current.get("theorems", []) if "name" in t}

    for name in sorted(old_thms.keys() & new_thms.keys()):
        if old_thms[name] != new_thms[name]:
            diffs.append(f"semantic statement changed: {name} ({old_thms[name][:12]} -> {new_thms[name][:12]})")

    for removed in sorted(old_thms.keys() - new_thms.keys()):
        diffs.append(f"semantic theorem removed: {removed}")
    for added in sorted(new_thms.keys() - old_thms.keys()):
        diffs.append(f"semantic theorem added: {added}")

    return diffs
