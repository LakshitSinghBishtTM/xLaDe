"""Unit tests for xlade.core.taxonomy and xlade.core.bisect."""

import pytest

from xlade.core import bisect, lean, taxonomy


@pytest.mark.parametrize(
    ("diagnostic", "expected_code"),
    [
        ("Foo.lean:12:4: error: unexpected token ':='; expected command", "C1_SYNTAX_MACRO"),
        ("Foo.lean:8:2: error: unknown identifier 'Nat.add_left_cancel'", "C2_IDENTIFIER_DEPRECATION"),
        ("Foo.lean:19:6: error: application type mismatch in argument", "C3_SIGNATURE_BINDER"),
        ("Foo.lean:25:4: error: failed to synthesize instance Add MyType", "C4_TYPECLASS_SYNTHESIS"),
        ("Foo.lean:31:2: error: tactic 'simp' failed, nested error: simp made no progress", "C5_SIMP_NORMAL_FORM"),
        ("Foo.lean:44:2: error: omega could not prove the goal", "C6_SOLVER_DECISION"),
        ("Foo.lean:51:2: error: type mismatch, t is not definitionally equal to u", "C7_DEFEQ_TRANSPARENCY"),
        (
            "Foo.lean:60:2: error: (deterministic) timeout at `elaborator`, maximum number of heartbeats",
            "C8_RESOURCE_HEARTBEAT",
        ),
    ],
)
def test_taxonomy_classifies_all_eight_decay_categories(diagnostic, expected_code):
    diag = taxonomy.classify_diagnostics(diagnostic)
    assert diag.code == expected_code
    assert diag.error_count >= 1
    assert diag.recommended_shims


def test_taxonomy_counts_warnings_and_deprecations():
    out = (
        "warning: Foo.lean:3:0: `String.mk` has been deprecated: Use `String.ofList`\n"
        "Foo.lean:9:4: error: unknown constant 'OldLemma'\n"
    )
    diag = taxonomy.classify_diagnostics(out)
    assert diag.code == "C2_IDENTIFIER_DEPRECATION"
    assert diag.warning_count == 1
    assert diag.deprecation_count == 1


def test_bisect_alive_across_sixteen_toolchains_uses_only_two_probes():
    toolchains = [f"v4.{20 + i}.0" for i in range(16)]

    def oracle(tc, shims):
        return lean.LeanResult(success=True, returncode=0)

    report = bisect.run_iterated_bisect(toolchains, oracle)
    assert report.overall_status == "alive"
    assert report.probes_executed == 2
    assert report.linear_equivalent == 16
    assert report.probe_savings_pct == 87.5
    assert report.transitions == []


def test_bisect_isolates_exact_monotone_transition_in_logarithmic_steps():
    toolchains = [f"v4.{20 + i}.0" for i in range(16)]

    def oracle(tc, shims):
        idx = toolchains.index(tc)
        if idx <= 10:
            return lean.LeanResult(success=True, returncode=0)
        return lean.LeanResult(success=False, returncode=1, stdout="A.lean:1:1: error: unknown identifier 'gone'")

    report = bisect.run_iterated_bisect(toolchains, oracle, try_shims=False)
    assert report.overall_status == "broken"
    assert len(report.transitions) == 1
    tr = report.transitions[0]
    assert (tr.last_good_index, tr.first_bad_index) == (10, 11)
    assert tr.decay_code == "C2_IDENTIFIER_DEPRECATION"
    assert report.probes_executed == 6  # 2 endpoints + log2(16)=4 steps


def test_bisect_handles_non_monotone_transient_regression():
    # Theorem 5: Even with non-monotone [T, T, F, T, T, F, F], returns an exact T -> F boundary.
    toolchains = [f"v4.{i}.0" for i in range(7)]
    pattern = [True, True, False, True, True, False, False]

    def oracle(tc, shims):
        ok = pattern[toolchains.index(tc)]
        return lean.LeanResult(
            success=ok, returncode=0 if ok else 1, stdout="" if ok else "X.lean:1:1: error: tactic 'rfl' failed"
        )

    report = bisect.run_iterated_bisect(toolchains, oracle, try_shims=False)
    assert len(report.transitions) == 1
    tr = report.transitions[0]
    assert pattern[tr.last_good_index] is True
    assert pattern[tr.first_bad_index] is False
    assert tr.first_bad_index == tr.last_good_index + 1


def test_iterated_shim_bisect_recovers_type_ii_and_uncovers_masked_second_fault():
    toolchains = [f"v4.{20 + i}.0" for i in range(12)]

    def oracle(tc, shims):
        idx = toolchains.index(tc)
        # Fault 1 at idx >= 4: heartbeat timeout, recoverable by heartbeat-400k
        if idx >= 4 and "heartbeat-400k" not in shims and "combo-compat" not in shims:
            return lean.LeanResult(
                success=False,
                returncode=1,
                stdout="P.lean:4:2: error: (deterministic) timeout at `elaborator`, maximum number of heartbeats",
            )
        # Fault 2 (masked until Fault 1 is shimmed!) at idx >= 9: structural unknown identifier
        if idx >= 9:
            return lean.LeanResult(
                success=False,
                returncode=1,
                stdout="P.lean:18:5: error: unknown identifier 'Mathlib.OldName'",
            )
        return lean.LeanResult(success=True, returncode=0)

    report = bisect.run_iterated_bisect(toolchains, oracle, try_shims=True)

    assert report.overall_status == "broken"
    assert len(report.transitions) == 2

    first, second = report.transitions
    assert (first.last_good_index, first.first_bad_index) == (3, 4)
    assert first.decay_code == "C8_RESOURCE_HEARTBEAT"
    assert first.recovered_by_shim == "heartbeat-400k"
    assert "Type-II" in first.mortality_class

    assert (second.last_good_index, second.first_bad_index) == (8, 9)
    assert second.decay_code == "C2_IDENTIFIER_DEPRECATION"
    assert second.recovered_by_shim is None
    assert "Type-III" in second.mortality_class


def test_iterated_shim_bisect_recovers_all_the_way_to_latest():
    toolchains = [f"v4.{25 + i}.0" for i in range(8)]

    def oracle(tc, shims):
        idx = toolchains.index(tc)
        if idx >= 3 and "backward-defeq" not in shims:
            return lean.LeanResult(
                success=False,
                returncode=1,
                stdout="P.lean:2:2: error: t is not definitionally equal to u",
            )
        return lean.LeanResult(success=True, returncode=0)

    report = bisect.run_iterated_bisect(toolchains, oracle, try_shims=True)
    assert report.overall_status == "recovered_to_latest"
    assert report.active_shims == ["backward-defeq"]
    assert len(report.transitions) == 1
    assert report.transitions[0].recovered_by_shim == "backward-defeq"
