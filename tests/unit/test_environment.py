import pytest

from xlade.core import environment

TOOLCHAIN = "leanprover/lean4:v4.29.0-rc8"


def _snapshot(**overrides):
    snapshot = {
        "project_dir": "experiments/exp-x/proj",
        "toolchain": TOOLCHAIN,
        "manifest": {
            "sha256": "aaa",
            "packages": [
                {"name": "mathlib", "rev": "1111111111111111"},
                {"name": "aesop", "rev": "2222222222222222"},
            ],
        },
        "project_rev": "abcdef0123456789",
    }
    snapshot.update(overrides)
    return snapshot


@pytest.mark.parametrize(
    "toolchain",
    [
        "leanprover/lean4:v4.29.0-rc8",
        "leanprover/lean4:v4.32.2",
        "v4.32.2",
        "leanprover/lean4-nightly:nightly-2026-01-31",
    ],
)
def test_is_pinned_accepts_exact_versions(toolchain):
    assert environment.is_pinned(toolchain)


@pytest.mark.parametrize("toolchain", ["leanprover/lean4:stable", "stable", "beta", "unspecified", "", None])
def test_is_pinned_rejects_moving_channels(toolchain):
    assert not environment.is_pinned(toolchain)


def test_declared_mismatch_reports_disagreement():
    snapshot = {"declared_toolchain": TOOLCHAIN, "project_toolchain": "leanprover/lean4:v4.32.2"}
    message = environment.declared_mismatch(snapshot)
    assert TOOLCHAIN in message
    assert "v4.32.2" in message


def test_declared_mismatch_none_when_they_agree():
    snapshot = {"declared_toolchain": TOOLCHAIN, "project_toolchain": TOOLCHAIN + "\n"}
    assert environment.declared_mismatch(snapshot) is None


def test_declared_mismatch_ignores_channels_and_missing_projects():
    assert environment.declared_mismatch({"declared_toolchain": "stable", "project_toolchain": "v4.1.0"}) is None
    assert environment.declared_mismatch({"declared_toolchain": TOOLCHAIN, "project_toolchain": None}) is None


def test_compare_identical_snapshots_have_no_drift():
    assert environment.compare(_snapshot(), _snapshot()) == []


def test_compare_reports_toolchain_change():
    drift = environment.compare(_snapshot(), _snapshot(toolchain="leanprover/lean4:v4.32.2"))
    assert drift == [f"toolchain: recorded {TOOLCHAIN}, now leanprover/lean4:v4.32.2"]


def test_compare_names_the_package_whose_revision_moved():
    now = _snapshot(
        manifest={
            "sha256": "bbb",
            "packages": [
                {"name": "mathlib", "rev": "9999999999999999"},
                {"name": "aesop", "rev": "2222222222222222"},
            ],
        }
    )
    drift = environment.compare(_snapshot(), now)
    assert "lake-manifest.json: contents changed" in drift
    assert "package mathlib: 111111111111 -> 999999999999" in drift
    assert not any("aesop" in line for line in drift)


def test_compare_reports_added_and_removed_packages():
    now = _snapshot(manifest={"sha256": "ccc", "packages": [{"name": "batteries", "rev": "3333333333333333"}]})
    drift = environment.compare(_snapshot(), now)
    assert "package mathlib: removed" in drift
    assert "package aesop: removed" in drift
    assert "package batteries: added at 333333333333" in drift


def test_compare_reports_manifest_disappearing():
    drift = environment.compare(_snapshot(), _snapshot(manifest=None))
    assert drift == ["lake-manifest.json: was present, now missing"]


def test_compare_reports_project_revision_change():
    drift = environment.compare(_snapshot(), _snapshot(project_rev="fedcba9876543210"))
    assert drift == ["project revision: abcdef012345 -> fedcba987654"]


def test_compare_reports_missing_project_directory():
    drift = environment.compare(_snapshot(), _snapshot(project_dir=None))
    assert drift[0].startswith("project directory not found")
