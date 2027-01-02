"""Core assurance, reproducibility, and kernel-replay primitives for xLaDe."""

from __future__ import annotations

from xlade.core.audit import audit_project, compare_capsules
from xlade.core.bisect import BisectReport, TransitionRecord, run_iterated_bisect
from xlade.core.fragility import analyze_static_fragility, classify_risk_tier, evaluate_project_fragility
from xlade.core.replay import cross_version_replay, export_project_terms, replay_archive, run_external_checkers
from xlade.core.shim import SHIM_CATALOG, flags_for_shims, virtual_sysroot_env
from xlade.core.taxonomy import DECAY_CLASSES, DecayDiagnosis, classify_diagnostics

__all__ = [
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
