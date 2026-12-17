"""Integration tests for Semantic Proof Capsules across export, import, and diff."""

import tarfile

from xlade.cli import diff, export_run, import_run
from xlade.cli.exitcodes import ExitCode
from xlade.core import runs


def test_export_with_capsule_flag_packs_and_restores_capsule_json(tmp_project, set_mode):
    set_mode("experimental")
    (tmp_project / ".xlade").mkdir()
    (tmp_project / ".xlade" / "experiments.lock").write_text("")
    (tmp_project / ".xlade" / "last-run").write_text("exp-x\n")

    capsule = {
        "capsule_schema": 1,
        "modules": ["Main"],
        "counts": {"theorems_total": 1, "user_theorems": 1, "definitions": 0, "inductives": 0, "declared_axioms": 0},
        "axioms": ["propext"],
        "standard_axioms": ["propext"],
        "nonstandard_axioms": [],
        "declared_axioms": [],
        "trust_hazards": [],
        "theorems": [{"name": "Main.goal", "module": "Main", "type_sha256": "a" * 64, "axioms": ["propext"]}],
        "semantic_sha256": "b" * 64,
        "sound": True,
    }
    run_id = "20261217-120000"
    runs.save(
        {
            "run_id": run_id,
            "experiment_id": "exp-x",
            "mode": "experimental",
            "status": "success",
            "environment": {"toolchain": "leanprover/lean4:v4.29.0"},
            "capsule": capsule,
        }
    )

    archive = tmp_project / "cap.tar"
    assert export_run.run(run_id, str(archive), include_capsule=True) == ExitCode.OK

    with tarfile.open(archive) as tar:
        assert set(tar.getnames()) == {"run.json", "capsule.json"}

    # Remove run record and re-import into workspace, confirming capsule survives round-trip.
    (tmp_project / ".xlade" / "runs" / f"{run_id}.json").unlink()
    assert import_run.run(str(archive)) == ExitCode.OK
    restored = runs.load(run_id)
    assert restored["capsule"]["semantic_sha256"] == "b" * 64


def test_diff_flags_type_iv_silent_axiom_drift_when_both_runs_succeeded(initialized_project, capsys):
    base_cap = {
        "capsule_schema": 1,
        "axioms": [],
        "trust_hazards": [],
        "theorems": [{"name": "Tiny.t", "type_sha256": "1" * 64}],
        "semantic_sha256": "a" * 64,
        "sound": True,
    }
    tampered_cap = {
        "capsule_schema": 1,
        "axioms": ["sorryAx"],
        "trust_hazards": ["incomplete_proof:sorryAx"],
        "theorems": [{"name": "Tiny.t", "type_sha256": "2" * 64}],
        "semantic_sha256": "c" * 64,
        "sound": False,
    }
    env = {"toolchain": "leanprover/lean4:v4.29.0", "host": {"system": "Linux", "machine": "x86_64", "libc": "glibc"}}
    runs.save(
        {
            "run_id": "20261217-010000",
            "experiment_id": "exp-x",
            "status": "success",
            "environment": env,
            "capsule": base_cap,
        }
    )
    runs.save(
        {
            "run_id": "20261217-020000",
            "experiment_id": "exp-x",
            "status": "success",
            "environment": env,
            "capsule": tampered_cap,
        }
    )

    assert diff.run("20261217-010000", "20261217-020000") == ExitCode.OK
    out = capsys.readouterr().out
    assert "[diff]   semantic soundness: run A True, run B False" in out
    assert "[diff]   semantic axiom added: sorryAx" in out
    assert "[diff]   semantic statement changed: Tiny.t" in out
