"""
xlade.core.bisect
~~~~~~~~~~~~~~~~~

Iterated Toolchain Bisection with Non-Invasive Option Shims.

Implements the algorithm mechanized in Theorems 5-7 of `XladeSpec.lean`:
given an ordered sequence of `N >= 2` Lean toolchains `[v_0, ..., v_{N-1}]` and
a build oracle, locates exact atomic `pass -> fail` breaking transitions in
`O(log N)` probes, classifies each failure into the 8-class Proof Decay
Taxonomy, tests external Virtual Sysroot option shims (Type-II recovery), and
iterates across `[i + 1, N - 1]` whenever a shim recovers `v_{i+1}` to uncover
masked downstream breakages.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from xlade.core import lean, shim, taxonomy

# ProbeFn(toolchain, active_shims) -> LeanResult
ProbeFn = Callable[[str, tuple[str, ...]], lean.LeanResult]


@dataclass
class TransitionRecord:
    last_good_index: int
    last_good_toolchain: str
    first_bad_index: int
    first_bad_toolchain: str
    decay_code: str
    decay_label: str
    primary_error: str
    mortality_class: str
    recovered_by_shim: str | None = None
    active_shims_before: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "last_good_index": self.last_good_index,
            "last_good_toolchain": self.last_good_toolchain,
            "first_bad_index": self.first_bad_index,
            "first_bad_toolchain": self.first_bad_toolchain,
            "decay_code": self.decay_code,
            "decay_label": self.decay_label,
            "primary_error": self.primary_error,
            "mortality_class": self.mortality_class,
            "recovered_by_shim": self.recovered_by_shim,
            "active_shims_before": list(self.active_shims_before),
        }


@dataclass
class BisectReport:
    toolchains: list[str]
    overall_status: str
    probes_executed: int
    linear_equivalent: int
    active_shims: list[str] = field(default_factory=list)
    transitions: list[TransitionRecord] = field(default_factory=list)
    probe_trace: list[dict] = field(default_factory=list)
    baseline_diagnosis: dict | None = None

    @property
    def probe_savings_pct(self) -> float:
        if self.linear_equivalent <= 0:
            return 0.0
        saved = self.linear_equivalent - self.probes_executed
        return round(100.0 * saved / self.linear_equivalent, 1)

    def to_dict(self) -> dict:
        return {
            "toolchains": self.toolchains,
            "overall_status": self.overall_status,
            "probes_executed": self.probes_executed,
            "linear_equivalent": self.linear_equivalent,
            "probe_savings_pct": self.probe_savings_pct,
            "active_shims": self.active_shims,
            "transitions": [t.to_dict() for t in self.transitions],
            "probe_trace": self.probe_trace,
            "baseline_diagnosis": self.baseline_diagnosis,
        }


def run_iterated_bisect(
    toolchains: list[str],
    probe_fn: ProbeFn,
    try_shims: bool = True,
) -> BisectReport:
    """
    Execute Iterated Toolchain Bisection across `toolchains` (`len >= 2`).

    Memoizes `(index, active_shims)` probes so repeated endpoint checks incur
    zero duplicate builds.
    """
    if len(toolchains) < 2:
        raise ValueError("bisection requires at least 2 ordered toolchains")

    cache: dict[tuple[int, tuple[str, ...]], lean.LeanResult] = {}
    trace: list[dict] = []

    def evaluate(idx: int, active_shims: tuple[str, ...]) -> lean.LeanResult:
        key = (idx, active_shims)
        if key not in cache:
            res = probe_fn(toolchains[idx], active_shims)
            cache[key] = res
            trace.append(
                {
                    "step": len(trace) + 1,
                    "index": idx,
                    "toolchain": toolchains[idx],
                    "shims": list(active_shims),
                    "passed": bool(res.success),
                }
            )
        return cache[key]

    n = len(toolchains)
    active_shims: tuple[str, ...] = ()
    transitions: list[TransitionRecord] = []

    # 1. Verify baseline `v_0`.
    r_lo = evaluate(0, active_shims)
    if not r_lo.success:
        diag = taxonomy.classify_diagnostics(r_lo.stdout + "\n" + r_lo.stderr)
        recovered = None
        if try_shims:
            recovered = _find_recovering_shim(0, active_shims, diag, evaluate)
        if recovered is None:
            return BisectReport(
                toolchains=toolchains,
                overall_status="baseline_failed",
                probes_executed=len(cache),
                linear_equivalent=n,
                active_shims=list(active_shims),
                transitions=[],
                probe_trace=trace,
                baseline_diagnosis=diag.to_dict(),
            )
        active_shims = (*active_shims, recovered)

    lo = 0
    hi = n - 1

    # 2. Iterated Shim-Bisection loop (Theorem 7: `hi - lo` shrinks strictly each round).
    while lo < hi:
        r_hi = evaluate(hi, active_shims)
        if r_hi.success:
            status = "alive" if not active_shims else "recovered_to_latest"
            return BisectReport(
                toolchains=toolchains,
                overall_status=status,
                probes_executed=len(cache),
                linear_equivalent=n,
                active_shims=list(active_shims),
                transitions=transitions,
                probe_trace=trace,
            )

        # Binary search invariant: evaluate(lo, active_shims) == True, evaluate(hi, active_shims) == False
        left, right = lo, hi
        while right - left > 1:
            mid = (left + right) // 2
            if evaluate(mid, active_shims).success:
                left = mid
            else:
                right = mid

        bad_res = evaluate(right, active_shims)
        diag = taxonomy.classify_diagnostics(bad_res.stdout + "\n" + bad_res.stderr)

        winning_shim = None
        if try_shims:
            winning_shim = _find_recovering_shim(right, active_shims, diag, evaluate)

        if winning_shim is not None:
            transitions.append(
                TransitionRecord(
                    last_good_index=left,
                    last_good_toolchain=toolchains[left],
                    first_bad_index=right,
                    first_bad_toolchain=toolchains[right],
                    decay_code=diag.code,
                    decay_label=diag.label,
                    primary_error=diag.primary_error,
                    mortality_class="Type-II (Option-Recoverable)",
                    recovered_by_shim=winning_shim,
                    active_shims_before=active_shims,
                )
            )
            active_shims = (*active_shims, winning_shim)
            lo = right
        else:
            transitions.append(
                TransitionRecord(
                    last_good_index=left,
                    last_good_toolchain=toolchains[left],
                    first_bad_index=right,
                    first_bad_toolchain=toolchains[right],
                    decay_code=diag.code,
                    decay_label=diag.label,
                    primary_error=diag.primary_error,
                    mortality_class="Type-III (Structural / Elaborator Breakage)",
                    recovered_by_shim=None,
                    active_shims_before=active_shims,
                )
            )
            return BisectReport(
                toolchains=toolchains,
                overall_status="broken",
                probes_executed=len(cache),
                linear_equivalent=n,
                active_shims=list(active_shims),
                transitions=transitions,
                probe_trace=trace,
            )

    status = "alive" if not active_shims else "recovered_to_latest"
    return BisectReport(
        toolchains=toolchains,
        overall_status=status,
        probes_executed=len(cache),
        linear_equivalent=n,
        active_shims=list(active_shims),
        transitions=transitions,
        probe_trace=trace,
    )


def _find_recovering_shim(
    idx: int,
    active_shims: tuple[str, ...],
    diag: taxonomy.DecayDiagnosis,
    evaluate: Callable[[int, tuple[str, ...]], lean.LeanResult],
) -> str | None:
    """Try taxonomy-recommended external shims (plus `combo-compat`) at `idx`."""
    candidates = list(diag.recommended_shims)
    if "combo-compat" not in candidates:
        candidates.append("combo-compat")

    for candidate in candidates:
        if candidate in active_shims or candidate not in shim.SHIM_CATALOG:
            continue
        trial = (*active_shims, candidate)
        if evaluate(idx, trial).success:
            return candidate
    return None
