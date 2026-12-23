"""
xLaDe — eXperimental Lean 4 advanced Development ecosystem.

Public Python API for non-invasive Lean 4 proof lifecycle assurance:
  - Semantic Proof Capsules (`audit_project`, `compare_capsules`)
  - Ephemeral Virtual Sysroot Overlays (`virtual_sysroot_env`, `flags_for_shims`)
  - Proof Decay Taxonomy & Iterated Shim-Bisection (`classify_diagnostics`, `run_iterated_bisect`)
  - Perturbation Proof Fragility Index (`evaluate_project_fragility`, `analyze_static_fragility`)
  - Cross-Release `lean4export` 3.1.0 Kernel Replay (`export_project_terms`, `replay_archive`, `cross_version_replay`)
"""

from __future__ import annotations

from xlade.core.audit import audit_project, compare_capsules
from xlade.core.bisect import BisectReport, TransitionRecord, run_iterated_bisect
from xlade.core.fragility import analyze_static_fragility, classify_risk_tier, evaluate_project_fragility
from xlade.core.replay import cross_version_replay, export_project_terms, replay_archive, run_external_checkers
from xlade.core.shim import SHIM_CATALOG, flags_for_shims, virtual_sysroot_env
from xlade.core.taxonomy import DECAY_CLASSES, DecayDiagnosis, classify_diagnostics

__version__ = "2.3.0"
__model__ = "Hippasus"

__all__ = [
    "__model__",
    "__version__",
    "BisectReport",
    "DECAY_CLASSES",
    "DecayDiagnosis",
    "SHIM_CATALOG",
    "TransitionRecord",
    "analyze_static_fragility",
    "audit_project",
    "classify_diagnostics",
    "classify_risk_tier",
    "compare_capsules",
    "cross_version_replay",
    "evaluate_project_fragility",
    "export_project_terms",
    "flags_for_shims",
    "replay_archive",
    "run_external_checkers",
    "run_iterated_bisect",
    "virtual_sysroot_env",
]
