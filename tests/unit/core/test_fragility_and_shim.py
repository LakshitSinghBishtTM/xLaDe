"""Unit tests for xlade.core.fragility and xlade.core.shim."""

import pytest

from xlade.core import fragility, lean, shim


def test_static_fragility_distinguishes_hardened_and_brittle_projects(tmp_path):
    hardened = tmp_path / "hardened"
    hardened.mkdir()
    (hardened / "lean-toolchain").write_text("leanprover/lean4:v4.29.0\n")
    (hardened / "lake-manifest.json").write_text('{"packages": []}\n')
    (hardened / "A.lean").write_text(
        "-- comment mentioning simp and sorry is ignored\n"
        "theorem a (n : Nat) : n + 0 = n := by simp only [Nat.add_zero]\n"
        "theorem b : True := trivial\n"
    )

    brittle = tmp_path / "brittle"
    brittle.mkdir()
    (brittle / "lean-toolchain").write_text("leanprover/lean4:stable\n")
    (brittle / "B.lean").write_text(
        "set_option maxHeartbeats 900000\n"
        "theorem c (n : Nat) : n + 0 = n := by\n"
        "  rename_i h\n"
        "  simp\n"
        "theorem d : 1 + 1 = 2 := by decide\n"
    )

    h_rep = fragility.evaluate_project_fragility(str(hardened))
    b_rep = fragility.evaluate_project_fragility(str(brittle))

    assert h_rep["pfi"] < 0.05
    assert h_rep["risk_tier"] == "LOW"
    assert h_rep["markers"]["unconstrained_simp"] == 0
    assert h_rep["markers"]["simp_only"] == 1

    assert b_rep["pfi"] > h_rep["pfi"] + 0.30
    assert b_rep["markers"]["unconstrained_simp"] == 1
    assert b_rep["markers"]["positional_binders"] == 1
    assert b_rep["markers"]["option_overrides"] == 1
    assert not b_rep["pinned_toolchain"]
    assert b_rep["recommendations"]


def test_dynamic_chaos_fragility_combines_static_and_perturbation_weights(tmp_path):
    (tmp_path / "lean-toolchain").write_text("leanprover/lean4:v4.29.0\n")
    (tmp_path / "lake-manifest.json").write_text('{"packages": []}\n')
    (tmp_path / "Main.lean").write_text("theorem t : 1 = 1 := rfl\n")

    # Fail all 3 chaos probes -> chaos_score = 1.0, static_score = 0.0 -> PFI = 0.55
    rep = fragility.evaluate_project_fragility(
        str(tmp_path),
        perturbation_runner=lambda flags: lean.LeanResult(success=False, returncode=1),
    )
    assert rep["dynamic_enabled"] is True
    assert rep["chaos_score"] == 1.0
    assert rep["pfi"] == 0.55
    assert rep["risk_tier"] == "HIGH"


def test_shim_catalog_and_flag_validation():
    flags = shim.flags_for_shims(["heartbeat-400k", "warning-as-error-off", "heartbeat-400k"])
    assert flags == ("-DmaxHeartbeats=400000", "-Dweak.warningAsError=false")

    with pytest.raises(ValueError, match="unknown shim"):
        shim.flags_for_shims(["nonexistent-shim"])

    with pytest.raises(ValueError, match="unsafe or unsupported"):
        with shim.virtual_sysroot_env("leanprover/lean4:v4.29.0", ["--run /etc/passwd"]):
            pass


@pytest.mark.parametrize(
    ("score", "tier"),
    [
        (0.0, "LOW"),
        (0.2499, "LOW"),
        (0.25, "MODERATE"),
        (0.5499, "MODERATE"),
        (0.55, "HIGH"),
        (1.0, "HIGH"),
    ],
)
def test_classify_risk_tier_boundaries(score, tier):
    assert fragility.classify_risk_tier(score) == tier


def test_virtual_sysroot_empty_flags_passes_toolchain_straight_through():
    with shim.virtual_sysroot_env("leanprover/lean4:v4.29.0", ()) as env:
        assert env == {"ELAN_TOOLCHAIN": "leanprover/lean4:v4.29.0"}


def test_strip_lean_comments_ignores_nested_block_comments_and_string_literals(tmp_path):
    (tmp_path / "lean-toolchain").write_text("leanprover/lean4:v4.29.0\n")
    (tmp_path / "lake-manifest.json").write_text('{"packages": []}\n')
    (tmp_path / "Nested.lean").write_text(
        "/- outer comment with simp and sorry\n"
        "   /- nested comment with theorem fake : False := sorry -/\n"
        "   still inside outer comment: rename_i x; omega -/\n"
        'def msg : String := "theorem not_a_decl : True := by simp \\"sorry\\" omega"\n'
        "theorem real_one (n : Nat) : n = n := rfl\n"
    )
    rep = fragility.analyze_static_fragility(str(tmp_path))
    assert rep["declarations"] == 2  # `def msg` and `theorem real_one`
    assert rep["markers"]["unconstrained_simp"] == 0
    assert rep["markers"]["solver_tactics"] == 0
    assert rep["markers"]["positional_binders"] == 0
    assert rep["markers"]["proof_gaps"] == 0


def test_strip_lean_comments_line_comment_with_block_opener_does_not_swallow_code():
    source = (
        "-- line comment mentioning /- block opener without closer\n"
        "theorem real_gap : True := by\n"
        "  sorry\n"
        "-- closing token -/ in a later line comment\n"
    )
    stripped = fragility.strip_lean_comments(source)
    assert stripped.count("\n") == source.count("\n")
    assert "theorem real_gap" in stripped
    assert "sorry" in stripped
