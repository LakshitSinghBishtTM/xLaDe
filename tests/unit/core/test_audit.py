"""Unit tests for xlade.core.audit: module discovery, probe parsing, hazard detection, and capsule diffs."""

import pytest

from xlade.core import audit


def test_discover_modules_reads_nested_olean_tree(tmp_path):
    lib = tmp_path / ".lake" / "build" / "lib" / "lean"
    (lib / "Analysis" / "Measure").mkdir(parents=True)
    (lib / "Main.olean").write_bytes(b"")
    (lib / "Analysis" / "Measure" / "Basic.olean").write_bytes(b"")
    (lib / "Analysis" / "notes.txt").write_text("ignored")

    assert audit.discover_modules(str(tmp_path)) == ["Analysis.Measure.Basic", "Main"]


def test_discover_modules_is_empty_before_a_build(tmp_path):
    assert audit.discover_modules(str(tmp_path)) == []


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("MyLib.main_theorem", True),
        ("XladeSpec.bisectStep_sound", True),
        ("MyLib.Foo.inj", False),
        ("MyLib.Foo.injEq", False),
        ("MyLib.Foo.sizeOf_spec", False),
        ("MyLib.step.eq_1", False),
        ("MyLib.proof.match_1_2", False),
        ("MyLib._private_helper", False),
        ("_internal", False),
    ],
)
def test_is_user_theorem_filters_compiler_generated_helpers(name, expected):
    assert audit.is_user_theorem(name) is expected


def test_statement_hash_ignores_hygiene_suffixes_and_whitespace():
    t1 = "forall (x._@.Foo.123._hyg.4 : Nat),   Eq Nat x._@.Foo.123._hyg.4 x._@.Foo.123._hyg.4"
    t2 = "forall (x : Nat), Eq Nat x x"
    assert audit.hash_statement("Foo.refl_nat", t1) == audit.hash_statement("Foo.refl_nat", t2)


def test_parse_probe_output_for_pure_and_classical_theorems():
    raw = "\n".join(
        [
            "IND\tCore\tCore.Tree",
            "DEF\tCore\tCore.depth\tsafe\tlocal",
            "THM\tCore\tCore.pure_thm\tEq Nat 2 2\t\t\t",
            "THM\tCore\tCore.classical_thm\tTrue\tpropext,Classical.choice,Quot.sound\t\t",
            "THM\tCore\tCore.Tree.sizeOf_spec\tEq Nat 1 1\t\t\t",
        ]
    )
    cap = audit.parse_probe_output(raw, modules=["Core"])

    assert cap["modules"] == ["Core"]
    assert cap["counts"] == {
        "theorems_total": 3,
        "user_theorems": 2,
        "definitions": 1,
        "inductives": 1,
        "declared_axioms": 0,
    }
    assert cap["standard_axioms"] == ["Classical.choice", "Quot.sound", "propext"]
    assert cap["nonstandard_axioms"] == []
    assert cap["trust_hazards"] == []
    assert [t["name"] for t in cap["theorems"]] == ["Core.classical_thm", "Core.pure_thm"]


def test_parse_probe_output_flags_every_type_iv_trust_hazard():
    raw = "\n".join(
        [
            "AXM\tHack\tHack.false_ax\tFalse",
            "DEF\tHack\tHack.c_hook\tsafe\textern",
            "DEF\tHack\tHack.raw_ptr\tunsafe\tlocal",
            "THM\tHack\tHack.gap_thm\tTrue\tsorryAx\t\t",
            "THM\tHack\tHack.oracle_thm\tTrue\tLean.ofReduceBool\tHack.c_hook\tHack.raw_ptr",
            "THM\tHack\tHack.aux_oracle\tTrue\tHack.aux_oracle._native.native_decide.ax_1\t\t",
            "THM\tHack\tHack.smuggled\tFalse\tHack.false_ax\t\t",
        ]
    )
    cap = audit.parse_probe_output(raw)

    assert "incomplete_proof:sorryAx" in cap["trust_hazards"]
    assert "compiler_oracle:Lean.ofReduceBool" in cap["trust_hazards"]
    assert "compiler_oracle:Hack.aux_oracle._native.native_decide.ax_1" in cap["trust_hazards"]
    assert "custom_axiom:Hack.aux_oracle._native.native_decide.ax_1" not in cap["trust_hazards"]
    assert "custom_axiom:Hack.false_ax" in cap["trust_hazards"]
    assert "extern_def:Hack.c_hook" in cap["trust_hazards"]
    assert "extern_dep:Hack.c_hook" in cap["trust_hazards"]
    assert "unsafe_def:Hack.raw_ptr" in cap["trust_hazards"]
    assert "unsafe_dep:Hack.raw_ptr" in cap["trust_hazards"]


def test_compare_capsules_detects_silent_semantic_and_axiom_drift():
    base_raw = "THM\tM\tM.goal\tforall (n : Nat), Eq Nat n n\tpropext\t\t"
    drifted_raw = "\n".join(
        [
            "THM\tM\tM.goal\tEq Nat 0 0\tpropext,sorryAx\t\t",
            "THM\tM\tM.extra\tTrue\t\t\t",
        ]
    )
    first = {**audit.parse_probe_output(base_raw), "sound": True}
    second = {**audit.parse_probe_output(drifted_raw), "sound": False}

    diffs = audit.compare_capsules(first, second, names=("run A", "run B"))

    assert "semantic soundness: run A True, run B False" in diffs
    assert "semantic axiom added: sorryAx" in diffs
    assert "semantic trust hazard introduced: incomplete_proof:sorryAx" in diffs
    assert any(line.startswith("semantic statement changed: M.goal") for line in diffs)
    assert "semantic theorem added: M.extra" in diffs


def test_compare_capsules_returns_empty_for_identical_or_missing_capsules():
    cap = {**audit.parse_probe_output("THM\tM\tM.t\tTrue\t\t\t"), "sound": True}
    assert audit.compare_capsules(cap, cap) == []
    assert audit.compare_capsules(None, cap) == []
    assert audit.compare_capsules({"error": "failed"}, cap) == []
