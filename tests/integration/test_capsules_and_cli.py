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

    assert diff.run("20261217-010000", "20261217-020000", as_json=True) == ExitCode.OK
    import json

    payload = json.loads(capsys.readouterr().out)
    assert payload["identical"] is False
    assert "semantic axiom added: sorryAx" in payload["semantic_differences"]


def test_standalone_lean_directory_works_without_xlade_init_and_replay_by_run_id(tmp_path, monkeypatch, capsys):
    import gzip
    import json

    from xlade.cli import fragility, replay
    from xlade.core import environment

    standalone = tmp_path / "ext_repo"
    standalone.mkdir()
    (standalone / "lean-toolchain").write_text("leanprover/lean4:v4.29.0\n")
    (standalone / "lake-manifest.json").write_text('{"packages": []}\n')
    (standalone / "lakefile.toml").write_text('name = "ext_repo"\n\n[[lean_lib]]\nname = "Ext"\n')
    (standalone / "Ext.lean").write_text("theorem ok (n : Nat) : n = n := rfl\n")

    assert environment.is_standalone_lean_dir(str(standalone)) is True
    assert fragility.run(str(standalone), static_only=True, as_json=True) == ExitCode.OK
    frag_payload = json.loads(capsys.readouterr().out)
    assert frag_payload["declarations"] == 1
    assert frag_payload["risk_tier"] == "LOW"
    assert not (standalone / ".xlade").exists()

    # Verify `xlade replay --run <run_id>` locates stored kernel proof terms from an imported run record
    ws = tmp_path / "ws"
    (ws / ".xlade" / "terms").mkdir(parents=True)
    (ws / ".xlade" / "experiments.lock").write_text("")
    terms_gz = ws / ".xlade" / "terms" / "20261218-090000.ndjson.gz"
    with gzip.open(terms_gz, "wb") as gz:
        gz.write(b"{}\n")
    monkeypatch.chdir(ws)
    runs.save(
        {
            "run_id": "20261218-090000",
            "experiment_id": "exp-imported",
            "status": "success",
            "environment": {"toolchain": "leanprover/lean4:v4.29.0"},
            "terms_archive": str(terms_gz),
        }
    )
    monkeypatch.setattr(
        replay.core_replay,
        "replay_archive",
        lambda path, **kw: {
            "replayed": True,
            "any_mode_passed": True,
            "modes": {"overlay": {"passed": True}},
            "external_checkers": {},
        },
    )
    assert replay.run(run_id="20261218-090000", as_json=True) == ExitCode.OK
    rep_payload = json.loads(capsys.readouterr().out)
    assert rep_payload["any_mode_passed"] is True


def test_standalone_audit_and_bisect_run_outside_any_xlade_workspace(tmp_path, monkeypatch, capsys):
    import json

    from xlade.cli import audit as audit_cli
    from xlade.cli import bisect as bisect_cli
    from xlade.core import environment, lean

    outside = tmp_path / "no_workspace_here"
    outside.mkdir()
    monkeypatch.chdir(outside)

    standalone = outside / "bare_lean_pkg"
    standalone.mkdir()
    (standalone / "lean-toolchain").write_text("leanprover/lean4:v4.29.0\n")
    (standalone / "lakefile.toml").write_text('name = "bare"\n\n[[lean_lib]]\nname = "Bare"\n')
    (standalone / "Bare.lean").write_text("theorem id_eq (x : Nat) : x = x := rfl\n")

    monkeypatch.setattr(
        audit_cli.core_audit,
        "audit_project",
        lambda project_dir, **kw: {
            "capsule_schema": 1,
            "modules": ["Bare"],
            "counts": {
                "theorems_total": 1,
                "user_theorems": 1,
                "definitions": 0,
                "inductives": 0,
                "declared_axioms": 0,
            },
            "axioms": [],
            "trust_hazards": [],
            "leanchecker": {"checked": True, "passed": True, "fresh": False, "detail": "ok"},
            "semantic_sha256": "f" * 64,
            "sound": True,
        },
    )
    assert audit_cli.run(str(standalone), as_json=True) == ExitCode.OK
    aud_payload = json.loads(capsys.readouterr().out)
    assert aud_payload["sound"] is True
    assert not (standalone / ".xlade").exists()
    assert not (outside / ".xlade").exists()

    monkeypatch.setattr(environment, "ensure_toolchain", lambda tc: "present")
    monkeypatch.setattr(
        lean,
        "run_isolated_project_build",
        lambda project_dir, env=None: lean.LeanResult(
            success="v4.29.0" in (env or {}).get("ELAN_TOOLCHAIN", ""),
            returncode=0 if "v4.29.0" in (env or {}).get("ELAN_TOOLCHAIN", "") else 1,
            stderr="" if "v4.29.0" in (env or {}).get("ELAN_TOOLCHAIN", "") else "error: unknown identifier 'foo'",
        ),
    )
    code = bisect_cli.run(str(standalone), ["v4.29.0", "v4.35.0"], try_shims=False, as_json=True)
    assert code == ExitCode.FAILURE
    bis_payload = json.loads(capsys.readouterr().out)
    assert bis_payload["overall_status"] == "broken"
    assert bis_payload["transitions"][0]["decay_code"] == "C2_IDENTIFIER_DEPRECATION"
    assert not (standalone / ".xlade").exists()
