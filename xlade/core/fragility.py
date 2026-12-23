"""
xlade.core.fragility
~~~~~~~~~~~~~~~~~~~~

Perturbation-Based Proof Fragility Index (PFI) for Lean 4 repositories.

Combines static tactic/environment brittleness analysis across `.lean` source
files (`static_score` in `[0, 1]`) with non-invasive Virtual Sysroot chaos
perturbation probes (`chaos_score` in `[0, 1]`) to predict vulnerability to
future toolchain upgrades before breakage occurs.
"""

from __future__ import annotations

import math
import os
import re
from collections.abc import Callable

from xlade.core import environment, lean

# Non-invasive stress perturbations ordered from mildest to strictest.
CHAOS_PROBES: tuple[dict[str, object], ...] = (
    {
        "id": "strict-warnings",
        "description": "Escalate deprecations & compiler warnings to errors",
        "weight": 0.35,
        "flags": ("-Dweak.warningAsError=true",),
    },
    {
        "id": "heartbeat-clamp-50k",
        "description": "Clamp elaboration budget to 25% of default (50,000 heartbeats)",
        "weight": 0.35,
        "flags": ("-DmaxHeartbeats=50000",),
    },
    {
        "id": "heartbeat-clamp-15k-strict",
        "description": "Clamp budget to 7.5% (15,000) & disable WHNF legacy fallback",
        "weight": 0.30,
        "flags": (
            "-DmaxHeartbeats=15000",
            "-Dweak.backward.whnf.reducibleClassField=false",
        ),
    },
)

_DECL_RE = re.compile(r"^\s*(?:private\s+|protected\s+|noncomputable\s+)*(?:theorem|lemma|def|example)\b", re.M)
_UNCONSTRAINED_SIMP_RE = re.compile(r"\bsimp\b(?!\s*(?:only\b|\?))")
_SIMP_ONLY_RE = re.compile(r"\bsimp\s+only\b")
_SOLVER_RE = re.compile(r"\b(?:decide|native_decide|omega|aesop|grind|bv_decide|linarith)\b")
_POSITIONAL_RE = re.compile(r"\b(?:rename_i|case\s+_)\b")
_LOCAL_OVERRIDE_RE = re.compile(r"\b(?:set_option|local\s+attribute|scoped\s+attribute)\b")
_GAP_RE = re.compile(r"\b(?:sorry|admit)\b")


def strip_lean_comments(source: str) -> str:
    """
    Strip Lean 4 line comments (`-- ...`), arbitrarily nested block comments
    (`/- ... -/`), and string literal contents (`"..."`) while preserving line
    breaks so declaration and tactic regexes never trigger false positives.
    """
    out: list[str] = []
    i = 0
    n = len(source)
    block_depth = 0
    in_string = False

    while i < n:
        ch = source[i]

        if in_string:
            if ch == "\\" and i + 1 < n:
                out.append("\n" if source[i + 1] == "\n" else " ")
                i += 2
                continue
            if ch == '"':
                in_string = False
                out.append('"')
                i += 1
                continue
            out.append("\n" if ch == "\n" else " ")
            i += 1
            continue

        if block_depth > 0:
            if ch == "/" and i + 1 < n and source[i + 1] == "-":
                block_depth += 1
                out.append("  ")
                i += 2
                continue
            if ch == "-" and i + 1 < n and source[i + 1] == "/":
                block_depth -= 1
                out.append("  ")
                i += 2
                continue
            out.append("\n" if ch == "\n" else " ")
            i += 1
            continue

        # Outside comments and strings
        if ch == "-" and i + 1 < n and source[i + 1] == "-":
            i += 2
            while i < n and source[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and source[i + 1] == "-":
            block_depth = 1
            out.append("  ")
            i += 2
            continue
        if ch == '"':
            in_string = True
            out.append('"')
            i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def collect_lean_files(project_dir: str) -> list[str]:
    """Return sorted `.lean` files inside `project_dir`, skipping `.lake/` and `.git/`."""
    found: list[str] = []
    for root, dirs, files in os.walk(project_dir):
        dirs[:] = [d for d in sorted(dirs) if d not in (".lake", ".git", "build", ".xlade")]
        for fname in sorted(files):
            if fname in ("lakefile.lean",):
                continue
            if fname.endswith(".lean"):
                found.append(os.path.join(root, fname))
    return found


def analyze_static_fragility(project_dir: str) -> dict:
    """
    Compute static proof-brittleness indicators and `static_score` in `[0, 1]`.

    Never modifies any file in `project_dir`.
    """
    files = collect_lean_files(project_dir)
    declarations = 0
    unconstrained_simp = 0
    simp_only = 0
    solver_calls = 0
    positional_refs = 0
    local_overrides = 0
    proof_gaps = 0
    total_loc = 0

    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                raw = f.read()
        except OSError:
            continue

        total_loc += sum(1 for ln in raw.splitlines() if ln.strip())
        cleaned = strip_lean_comments(raw)
        declarations += len(_DECL_RE.findall(cleaned))
        unconstrained_simp += len(_UNCONSTRAINED_SIMP_RE.findall(cleaned))
        simp_only += len(_SIMP_ONLY_RE.findall(cleaned))
        solver_calls += len(_SOLVER_RE.findall(cleaned))
        positional_refs += len(_POSITIONAL_RE.findall(cleaned))
        local_overrides += len(_LOCAL_OVERRIDE_RE.findall(cleaned))
        proof_gaps += len(_GAP_RE.findall(cleaned))

    toolchain = environment.read_project_toolchain(project_dir)
    pinned = environment.is_pinned(toolchain)
    has_manifest = os.path.isfile(os.path.join(project_dir, "lake-manifest.json"))

    denom = max(declarations, 1)
    # Smooth saturating hazard curves `1 - exp(-k * density)` keep each factor in [0, 1].
    simp_risk = 1.0 - math.exp(-0.9 * (unconstrained_simp / denom))
    solver_risk = 1.0 - math.exp(-0.5 * (solver_calls / denom))
    positional_risk = 1.0 - math.exp(-1.5 * (positional_refs / denom))
    override_risk = 1.0 - math.exp(-1.2 * (local_overrides / denom))
    gap_penalty = 0.25 if proof_gaps > 0 else 0.0
    pin_penalty = (0.0 if pinned else 0.20) + (0.0 if has_manifest else 0.05)

    raw_score = (
        0.35 * simp_risk
        + 0.20 * solver_risk
        + 0.15 * positional_risk
        + 0.10 * override_risk
        + gap_penalty
        + pin_penalty
    )
    static_score = round(min(max(raw_score, 0.0), 1.0), 4)

    recommendations: list[str] = []
    if not pinned:
        recommendations.append("Pin an exact release in lean-toolchain instead of a moving channel.")
    if unconstrained_simp > 0:
        recommendations.append(
            f"Freeze {unconstrained_simp} unconstrained `simp` tactic(s) to `simp only [...]` via `simp?`."
        )
    if positional_refs > 0:
        recommendations.append(
            f"Replace {positional_refs} positional `rename_i` / anonymous case binder(s) with explicit names."
        )
    if local_overrides > 0:
        recommendations.append(f"Audit {local_overrides} local `set_option` / scoped attribute override(s).")
    if proof_gaps > 0:
        recommendations.append(f"Eliminate {proof_gaps} incomplete `sorry`/`admit` placeholder(s).")

    return {
        "files_scanned": len(files),
        "lines_of_code": total_loc,
        "declarations": declarations,
        "pinned_toolchain": pinned,
        "has_manifest": has_manifest,
        "markers": {
            "unconstrained_simp": unconstrained_simp,
            "simp_only": simp_only,
            "solver_tactics": solver_calls,
            "positional_binders": positional_refs,
            "option_overrides": local_overrides,
            "proof_gaps": proof_gaps,
        },
        "static_score": static_score,
        "recommendations": recommendations,
    }


def classify_risk_tier(pfi: float) -> str:
    """Map a PFI score in `[0, 1]` to LOW, MODERATE, or HIGH mortality risk."""
    if pfi < 0.25:
        return "LOW"
    if pfi < 0.55:
        return "MODERATE"
    return "HIGH"


def evaluate_project_fragility(
    project_dir: str,
    perturbation_runner: Callable[[tuple[str, ...]], lean.LeanResult] | None = None,
) -> dict:
    """
    Compute the full Proof Fragility Index (PFI) combining static analysis and
    optional dynamic Virtual Sysroot chaos perturbations.
    """
    static_report = analyze_static_fragility(project_dir)
    static_score = static_report["static_score"]

    if perturbation_runner is None:
        pfi = static_score
        return {
            **static_report,
            "dynamic_enabled": False,
            "chaos_probes": [],
            "chaos_score": None,
            "pfi": pfi,
            "risk_tier": classify_risk_tier(pfi),
        }

    probe_results: list[dict] = []
    chaos_failure_weight = 0.0
    recommendations = list(static_report["recommendations"])

    for spec in CHAOS_PROBES:
        flags = tuple(spec["flags"])
        res = perturbation_runner(flags)
        passed = bool(res.success)
        if not passed:
            chaos_failure_weight += float(spec["weight"])
        probe_results.append(
            {
                "id": spec["id"],
                "description": spec["description"],
                "flags": list(flags),
                "weight": spec["weight"],
                "passed": passed,
            }
        )

    if not probe_results[0]["passed"]:
        recommendations.append("Resolve compiler/deprecation warnings exposed under `-DwarningAsError=true`.")
    if not probe_results[1]["passed"]:
        recommendations.append("Refactor high-heartbeat proofs failing under the 50k heartbeat clamp.")

    chaos_score = round(min(max(chaos_failure_weight, 0.0), 1.0), 4)
    pfi = round(min(max(0.45 * static_score + 0.55 * chaos_score, 0.0), 1.0), 4)

    return {
        **static_report,
        "recommendations": recommendations,
        "dynamic_enabled": True,
        "chaos_probes": probe_results,
        "chaos_score": chaos_score,
        "pfi": pfi,
        "risk_tier": classify_risk_tier(pfi),
    }
