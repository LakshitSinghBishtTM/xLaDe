"""
xlade.core.taxonomy
~~~~~~~~~~~~~~~~~~~

Formal 8-class Proof Decay Taxonomy for Lean 4 toolchain transitions.

When a Lean 4 proof fails under a newer toolchain, raw compiler output mixes
progress bars, cascading secondary errors, and warnings. This module extracts
structured error spans and classifies the root failure into one of eight
orthogonal proof-decay categories, mapping each category to candidate external
compatibility shims (Type-II option recovery).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Ordered from most specific causal mechanism to general structural errors.
DECAY_CLASSES: dict[str, dict[str, object]] = {
    "C8_RESOURCE_HEARTBEAT": {
        "label": "Elaboration Resource / Heartbeat Exhaustion",
        "shims": ["heartbeat-400k", "heartbeat-800k", "recdepth-4096"],
        "patterns": (
            r"deterministic timeout",
            r"maximum recursion depth",
            r"maxheartbeats",
            r"maxrecdepth",
            r"heartbeats",
        ),
    },
    "C5_SIMP_NORMAL_FORM": {
        "label": "Simp / Rewrite Normal-Form Drift",
        "shims": ["backward-defeq", "heartbeat-400k"],
        "patterns": (
            r"`?simp`? made no progress",
            r"tactic 'simp' failed",
            r"tactic 'simpa' failed",
            r"possibly looping simp theorem",
            r"tactic 'rewrite' failed",
            r"tactic 'rw' failed",
        ),
    },
    "C6_SOLVER_DECISION": {
        "label": "Decision Procedure / Automation Regression",
        "shims": ["heartbeat-400k", "backward-defeq"],
        "patterns": (
            r"omega could not prove",
            r"tactic 'omega' failed",
            r"tactic 'decide' failed",
            r"tactic 'native_decide' failed",
            r"tactic 'aesop' failed",
            r"tactic 'grind' failed",
            r"tactic 'bv_decide' failed",
            r"linarith failed",
        ),
    },
    "C4_TYPECLASS_SYNTHESIS": {
        "label": "Typeclass Instance Synthesis Divergence",
        "shims": ["backward-whnf", "heartbeat-400k"],
        "patterns": (
            r"failed to synthesize",
            r"failed to construct .* instance",
            r"typeclass instance problem",
            r"synthesis placeholder",
        ),
    },
    "C7_DEFEQ_TRANSPARENCY": {
        "label": "Definitional Equality / Universe Tightening",
        "shims": ["backward-defeq", "backward-whnf"],
        "patterns": (
            r"is not definitionally equal",
            r"tactic 'rfl' failed",
            r"universe level mismatch",
            r"stuck at solving universe constraint",
        ),
    },
    "C2_IDENTIFIER_DEPRECATION": {
        "label": "Identifier Rename / Deprecation / Missing Import",
        "shims": ["warning-as-error-off"],
        "patterns": (
            r"unknown identifier",
            r"unknown constant",
            r"unknown namespace",
            r"unknown module prefix",
            r"object file .* does not exist",
            r"bad import",
            r"has been deprecated",
        ),
    },
    "C1_SYNTAX_MACRO": {
        "label": "Parser / Surface Syntax / Macro Shift",
        "shims": ["backward-syntax"],
        "patterns": (
            r"unexpected token",
            r"expected token",
            r"expected command",
            r"unknown tactic",
            r"no applicable parser",
            r"elaboration function for .* has not been implemented",
            r"macro expansion",
        ),
    },
    "C3_SIGNATURE_BINDER": {
        "label": "Signature / Binder / Application Type Mismatch",
        "shims": ["backward-defeq", "backward-whnf"],
        "patterns": (
            r"application type mismatch",
            r"type mismatch",
            r"function expected at",
            r"too many arguments",
            r"invalid field",
            r"invalid projection",
        ),
    },
}

_ERROR_LINE_RE = re.compile(
    r"^(?:error:\s*)?(?P<file>[^\s:]+\.lean):(?P<line>\d+):(?P<col>\d+):\s*error(?:\([^)]*\))?:\s*(?P<msg>.*)$",
    re.IGNORECASE,
)
_WARN_LINE_RE = re.compile(r"\bwarning(?:\([^)]*\))?:", re.IGNORECASE)
_DEPRECATION_RE = re.compile(r"\bhas been deprecated\b", re.IGNORECASE)


@dataclass(frozen=True)
class DecayDiagnosis:
    code: str
    label: str
    primary_error: str
    error_count: int
    warning_count: int
    deprecation_count: int
    recommended_shims: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "label": self.label,
            "primary_error": self.primary_error,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "deprecation_count": self.deprecation_count,
            "recommended_shims": list(self.recommended_shims),
        }


def extract_error_blocks(output: str) -> list[str]:
    """
    Collect distinct compiler error blocks (header line + immediate detail lines)
    from combined Lean/Lake stdout and stderr.
    """
    blocks: list[list[str]] = []
    current: list[str] | None = None

    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if _ERROR_LINE_RE.match(line) or line.lower().startswith("error:"):
            if line.lower() in ("error: build failed", "error: lean exited with code 1"):
                if current is not None:
                    blocks.append(current)
                    current = None
                continue
            if current is not None:
                blocks.append(current)
            current = [line]
        elif current is not None and len(current) < 6:
            if not line.startswith(("trace:", "info:", "✖", "✔", "⣾", "⣷")):
                current.append(line)

    if current is not None:
        blocks.append(current)

    return [" ".join(block) for block in blocks]


def classify_diagnostics(output: str) -> DecayDiagnosis:
    """
    Classify raw Lean/Lake build output into one of the 8 formal Proof Decay Classes.
    """
    blocks = extract_error_blocks(output)
    warnings = sum(1 for ln in output.splitlines() if _WARN_LINE_RE.search(ln))
    deprecations = sum(1 for ln in output.splitlines() if _DEPRECATION_RE.search(ln))

    primary = blocks[0] if blocks else _fallback_first_line(output)
    search_corpus = "\n".join(blocks) if blocks else output

    for code, spec in DECAY_CLASSES.items():
        for pattern in spec["patterns"]:
            if re.search(pattern, search_corpus, flags=re.IGNORECASE):
                return DecayDiagnosis(
                    code=code,
                    label=str(spec["label"]),
                    primary_error=primary[:160],
                    error_count=max(len(blocks), 1 if "error" in output.lower() else 0),
                    warning_count=warnings,
                    deprecation_count=deprecations,
                    recommended_shims=tuple(spec["shims"]),
                )

    return DecayDiagnosis(
        code="C0_BUILD_INFRASTRUCTURE",
        label="Build Infrastructure / Unclassified Failure",
        primary_error=primary[:160],
        error_count=len(blocks),
        warning_count=warnings,
        deprecation_count=deprecations,
        recommended_shims=("warning-as-error-off", "heartbeat-400k"),
    )


def _fallback_first_line(output: str) -> str:
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    for ln in lines:
        if "error" in ln.lower():
            return ln
    return lines[-1] if lines else "no diagnostic output"
