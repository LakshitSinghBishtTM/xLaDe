"""Unit tests for `xlade.core.replay` and compressed kernel-term bundles."""

import gzip
import os

import pytest

from xlade.core import audit, bundle, replay


def test_parse_manifest_tsv_separates_user_theorems_from_compiler_helpers():
    raw = "\n".join(
        [
            "THM\tDemo\tDemo.main_thm",
            "THM\tDemo\tDemo.main_thm._proof_1",
            "THM\tDemo\tDemo.Color.noConfusion",
            "DEF\tDemo\tDemo.helper",
            "IND\tDemo\tDemo.Color",
        ]
    )
    parsed = replay.parse_manifest_tsv(raw)
    assert parsed["modules"] == ["Demo"]
    assert parsed["project_declarations"] == 5
    assert parsed["theorems_total"] == 3
    assert parsed["user_theorems"] == ["Demo.main_thm"]
    assert parsed["user_theorem_count"] == 1


def test_parse_replay_tsv_extracts_summary_and_missing_stdlib_constants():
    raw = "\n".join(
        [
            "ERR\t1\t1\tDemo.old_thm\t(kernel) unknown constant 'Nat.deleted_helper'",
            "SUMMARY\toverlay\t850\t9\t1\t4\t1\t0\t0\t412\t4.35.0",
        ]
    )
    parsed = replay.parse_replay_tsv(raw)
    assert parsed["mode"] == "overlay"
    assert parsed["target_lean_version"] == "4.35.0"
    assert parsed["passed"] is False
    assert parsed["project_declarations_accepted"] == 9
    assert parsed["project_declarations_rejected"] == 1
    assert parsed["theorems_accepted"] == 4
    assert parsed["theorems_rejected"] == 1
    assert parsed["theorem_survival_rate"] == 0.8
    assert parsed["missing_stdlib_constants"] == ["Nat.deleted_helper"]
    assert len(parsed["errors"]) == 1


def test_parse_replay_tsv_handles_missing_summary():
    parsed = replay.parse_replay_tsv("ERR\t1\t0\tFoo\tbad\n")
    assert parsed["passed"] is False
    assert "no SUMMARY" in parsed["error"]


@pytest.mark.parametrize(
    ("surface_ok", "shim_ok", "modes", "expected_prefix"),
    [
        (True, False, {}, "Alive"),
        (False, True, {}, "Type-II"),
        (False, False, {"overlay": {"passed": True}}, "Type-I"),
        (
            False,
            False,
            {"overlay": {"passed": False}, "bridged": {"passed": True}},
            "Type-IIIa",
        ),
        (
            False,
            False,
            {
                "overlay": {"passed": False},
                "bridged": {"passed": False},
                "foundation": {"passed": True},
            },
            "Type-IIIb",
        ),
        (
            False,
            False,
            {
                "overlay": {"passed": False},
                "bridged": {"passed": False},
                "foundation": {"passed": False},
            },
            "Type-IIIc",
        ),
    ],
)
def test_classify_replay_outcome_covers_full_mortality_hierarchy(surface_ok, shim_ok, modes, expected_prefix):
    verdict = replay.classify_replay_outcome(surface_ok, shim_ok, modes)
    assert verdict.startswith(expected_prefix)


def test_replay_archive_rejects_missing_file_and_invalid_mode(tmp_path):
    missing = replay.replay_archive(str(tmp_path / "nope.ndjson"))
    assert missing["replayed"] is False
    assert "archive not found" in missing["error"]

    dummy = tmp_path / "ok.ndjson"
    dummy.write_text("{}\n")
    with pytest.raises(ValueError, match="unsupported replay mode"):
        replay.replay_archive(str(dummy), modes=("bogus",))


def test_declared_lean_libs_reads_both_lakefile_lean_and_lakefile_toml(tmp_path):
    proj_toml = tmp_path / "proj_toml"
    proj_toml.mkdir()
    (proj_toml / "lakefile.toml").write_text(
        'name = "demo"\n\n[[lean_lib]]\nname = "Alpha"\n\n[[lean_lib]]\nname = "Beta"\n'
    )
    assert audit._declared_lean_libs(str(proj_toml)) == ["Alpha", "Beta"]

    proj_lean = tmp_path / "proj_lean"
    proj_lean.mkdir()
    (proj_lean / "lakefile.lean").write_text("import Lake\nopen Lake DSL\nlean_lib «Gamma» where\n")
    assert audit._declared_lean_libs(str(proj_lean)) == ["Gamma"]


def test_bundle_roundtrips_compressed_kernel_proof_terms_and_manifest(tmp_path):
    terms_src = tmp_path / "src_terms.ndjson.gz"
    with gzip.open(terms_src, "wb") as gz:
        gz.write(b'{"meta":{"format":{"version":"3.1.0"}}}\n')
    manifest_text = "THM\tTiny\tTiny.thm\n"

    tar_path = tmp_path / "bundle_with_terms.tar"
    rec = {"run_id": "20261218-010000", "experiment_id": "exp-tiny", "environment": {}}
    bundle.create(
        str(tar_path),
        rec,
        capsule={"sound": True, "semantic_sha256": "abc123"},
        terms_archive=str(terms_src),
        terms_manifest=manifest_text,
    )

    out_proj = tmp_path / "unpacked_proj.bundle"
    out_terms = tmp_path / "unpacked_terms.ndjson.gz"
    loaded = bundle.read(str(tar_path), str(out_proj), terms_dest=str(out_terms))

    assert loaded["has_kernel_terms"] is True
    assert loaded["capsule"]["sound"] is True
    assert os.path.isfile(out_terms)
    assert os.path.isfile(f"{out_terms}.manifest.tsv")
    with gzip.open(out_terms, "rt", encoding="utf-8") as gz:
        assert "3.1.0" in gz.read()
    with open(f"{out_terms}.manifest.tsv", encoding="utf-8") as mf:
        assert mf.read() == manifest_text
