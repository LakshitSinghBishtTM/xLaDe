import hashlib
import json
import subprocess

import pytest

from xlade.core import environment, lean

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


def test_compare_can_call_the_two_snapshots_something_else():
    drift = environment.compare(_snapshot(), _snapshot(toolchain="v4.32.2"), names=("run A", "run B"))
    assert drift == [f"toolchain: run A {TOOLCHAIN}, run B v4.32.2"]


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


# Captured from elan 4.5.0 (2026-11-30): bare names, sorted, one per line.
ELAN_LIST = (
    "leanprover/lean4-nightly:nightly-2026-01-31\n"
    "leanprover/lean4:stable\n"
    "leanprover/lean4:v4.29.0-rc8\n"
    "leanprover/lean4:v4.32.2\n"
    "mylocal\n"
)


def test_parse_toolchain_list_reads_real_elan_output():
    assert environment.parse_toolchain_list(ELAN_LIST) == [
        "leanprover/lean4-nightly:nightly-2026-01-31",
        "leanprover/lean4:stable",
        "leanprover/lean4:v4.29.0-rc8",
        "leanprover/lean4:v4.32.2",
        "mylocal",
    ]


def test_parse_toolchain_list_empty_message_is_not_a_toolchain():
    assert environment.parse_toolchain_list("no installed toolchains\n") == []


def test_parse_toolchain_list_tolerates_default_suffix_and_blank_lines():
    output = "\nleanprover/lean4:v4.29.0-rc8 (default)\nleanprover/lean4:stable (resolved from /x/lean-toolchain)\n\n"
    assert environment.parse_toolchain_list(output) == [
        "leanprover/lean4:v4.29.0-rc8",
        "leanprover/lean4:stable",
    ]


# --- reading a Lean project -------------------------------------------------------


@pytest.mark.parametrize("marker", ["lean-toolchain", "lake-manifest.json", "lakefile.lean", "lakefile.toml"])
def test_any_lake_file_marks_a_directory_as_a_project(tmp_path, marker):
    (tmp_path / marker).write_text("")
    assert environment.find_project_dir(str(tmp_path), {}) == str(tmp_path)


def test_directory_without_lake_files_is_not_a_project(tmp_path):
    (tmp_path / "README.md").write_text("")
    assert environment.find_project_dir(str(tmp_path), {}) is None


def test_declared_submodule_is_preferred_over_the_experiment_directory(tmp_project):
    exp = tmp_project / "experiments" / "exp-x"
    (exp / "proj").mkdir(parents=True)
    (exp / "lean-toolchain").write_text("v4.29.0")
    (exp / "proj" / "lean-toolchain").write_text("v4.32.2")
    config = {"setup": {"project_submodule": "experiments/exp-x/proj/"}}

    assert environment.find_project_dir(str(exp), config) == "experiments/exp-x/proj"


def test_unchecked_out_submodule_falls_back_to_other_candidates(tmp_project):
    exp = tmp_project / "experiments" / "exp-x"
    exp.mkdir(parents=True)
    (exp / "lake-manifest.json").write_text("{}")
    config = {"setup": {"project_submodule": "experiments/exp-x/missing"}}

    assert environment.find_project_dir(str(exp), config) == str(exp)


def test_experiment_directory_wins_over_its_subdirectories(tmp_path):
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "lean-toolchain").write_text("v4.1.0")
    (tmp_path / "lakefile.lean").write_text("")
    assert environment.find_project_dir(str(tmp_path), {}) == str(tmp_path)


def test_subdirectories_are_searched_in_name_order(tmp_path):
    for name in ["b-proj", "a-proj"]:
        (tmp_path / name).mkdir()
        (tmp_path / name / "lean-toolchain").write_text("v4.1.0")
    assert environment.find_project_dir(str(tmp_path), {}) == str(tmp_path / "a-proj")


def test_projects_nested_deeper_than_one_level_are_not_found(tmp_path):
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "a" / "b" / "lean-toolchain").write_text("v4.1.0")
    assert environment.find_project_dir(str(tmp_path), {}) is None


@pytest.mark.parametrize("setup", [None, "text", [], {"project_submodule": 5}, {}])
def test_malformed_setup_section_is_ignored(tmp_path, setup):
    (tmp_path / "lean-toolchain").write_text("v4.1.0")
    assert environment.find_project_dir(str(tmp_path), {"setup": setup}) == str(tmp_path)


def test_missing_experiment_directory_has_no_project(tmp_path):
    assert environment.find_project_dir(str(tmp_path / "gone"), {}) is None


def test_project_toolchain_is_read_and_stripped(tmp_path):
    (tmp_path / "lean-toolchain").write_text("leanprover/lean4:v4.29.0\n\n")
    assert environment.read_project_toolchain(str(tmp_path)) == "leanprover/lean4:v4.29.0"


@pytest.mark.parametrize("content", ["", "  \n"])
def test_empty_toolchain_file_counts_as_none(tmp_path, content):
    (tmp_path / "lean-toolchain").write_text(content)
    assert environment.read_project_toolchain(str(tmp_path)) is None


def test_missing_or_undecodable_toolchain_file_counts_as_none(tmp_path):
    assert environment.read_project_toolchain(str(tmp_path)) is None
    (tmp_path / "lean-toolchain").write_bytes(b"\xff\xfe\x00bad")
    assert environment.read_project_toolchain(str(tmp_path)) is None


def test_manifest_summary_lists_each_pinned_package(tmp_path):
    raw = json.dumps(
        {
            "packages": [
                {"name": "mathlib", "url": "https://example.com/mathlib", "rev": "a" * 40, "inputRev": "v4"},
                {"name": "aesop", "rev": "b" * 40},
            ]
        }
    ).encode()
    (tmp_path / "lake-manifest.json").write_bytes(raw)

    summary = environment.read_manifest(str(tmp_path))

    assert summary["sha256"] == hashlib.sha256(raw).hexdigest()
    assert summary["packages"] == [
        {"name": "mathlib", "url": "https://example.com/mathlib", "rev": "a" * 40, "input_rev": "v4"},
        {"name": "aesop", "url": None, "rev": "b" * 40, "input_rev": None},
    ]
    assert "unreadable" not in summary


def test_missing_manifest_is_none(tmp_path):
    assert environment.read_manifest(str(tmp_path)) is None


def test_unparsable_manifest_is_still_hashed_so_changes_show(tmp_path):
    (tmp_path / "lake-manifest.json").write_text("{not json")

    summary = environment.read_manifest(str(tmp_path))

    assert summary["unreadable"] is True
    assert summary["packages"] == []
    assert len(summary["sha256"]) == 64


@pytest.mark.parametrize(
    "content", ["[]", '"text"', "{}", '{"packages": null}', '{"packages": 5}', '{"packages": {"a": 1}}']
)
def test_manifest_without_a_package_list_has_no_packages(tmp_path, content):
    (tmp_path / "lake-manifest.json").write_text(content)
    assert environment.read_manifest(str(tmp_path))["packages"] == []


def test_manifest_entries_that_are_not_objects_are_skipped(tmp_path):
    (tmp_path / "lake-manifest.json").write_text(json.dumps({"packages": ["stray", {"name": "ok", "rev": "1"}, 3]}))
    assert [p["name"] for p in environment.read_manifest(str(tmp_path))["packages"]] == ["ok"]


# --- git revision -----------------------------------------------------------------


def _fake_git(monkeypatch, answers):
    """Replace environment._git: answers maps the git subcommand to its output (None = git failed)."""
    monkeypatch.setattr(environment, "_git", lambda project_dir, *args: answers[args[0]])


def test_folder_without_its_own_git_has_no_revision(tmp_path, monkeypatch):
    _fake_git(monkeypatch, {"rev-parse": "abc", "status": ""})
    assert environment.read_project_revision(str(tmp_path)) == (None, None)


def test_clean_and_dirty_checkouts(tmp_path, monkeypatch):
    (tmp_path / ".git").write_text("gitdir: ../.git/modules/x")  # a submodule has a .git file

    _fake_git(monkeypatch, {"rev-parse": "abc123", "status": ""})
    assert environment.read_project_revision(str(tmp_path)) == ("abc123", False)

    _fake_git(monkeypatch, {"rev-parse": "abc123", "status": " M file.lean"})
    assert environment.read_project_revision(str(tmp_path)) == ("abc123", True)


def test_unknown_commit_means_no_revision(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    _fake_git(monkeypatch, {"rev-parse": None, "status": ""})
    assert environment.read_project_revision(str(tmp_path)) == (None, None)


def test_unknown_dirty_state_is_none_not_false(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    _fake_git(monkeypatch, {"rev-parse": "abc123", "status": None})
    assert environment.read_project_revision(str(tmp_path)) == ("abc123", None)


def test_git_output_is_stripped_and_run_in_the_project(monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"], seen["kwargs"] = cmd, kwargs
        return subprocess.CompletedProcess(cmd, 0, stdout="abc123\n", stderr="")

    monkeypatch.setattr(environment.subprocess, "run", fake_run)

    assert environment._git("some/dir", "rev-parse", "HEAD") == "abc123"
    assert seen["cmd"] == ["git", "-C", "some/dir", "rev-parse", "HEAD"]
    assert seen["kwargs"]["timeout"] > 0


@pytest.mark.parametrize("failure", [FileNotFoundError(), subprocess.TimeoutExpired("git", 30)])
def test_git_that_cannot_run_is_none(monkeypatch, failure):
    def fake_run(cmd, **kwargs):
        raise failure

    monkeypatch.setattr(environment.subprocess, "run", fake_run)
    assert environment._git("d", "status") is None


def test_git_error_exit_is_none(monkeypatch):
    monkeypatch.setattr(
        environment.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 128, stdout="x", stderr="")
    )
    assert environment._git("d", "status") is None


# --- capture ----------------------------------------------------------------------


def _project(tmp_path, toolchain=TOOLCHAIN, manifest=True):
    project = tmp_path / "exp" / "proj"
    project.mkdir(parents=True)
    if toolchain is not None:
        (project / "lean-toolchain").write_text(toolchain + "\n")
    if manifest:
        (project / "lake-manifest.json").write_text(json.dumps({"packages": [{"name": "a", "rev": "1" * 40}]}))
    return tmp_path / "exp"


def test_capture_reads_the_project(tmp_path):
    exp = _project(tmp_path)

    snapshot = environment.capture(str(exp), {"lean_toolchain": "leanprover/lean4:stable"})

    assert snapshot["declared_toolchain"] == "leanprover/lean4:stable"
    assert snapshot["project_dir"] == str(exp / "proj")
    assert snapshot["project_toolchain"] == TOOLCHAIN
    assert snapshot["toolchain"] == TOOLCHAIN
    assert snapshot["pinned"] is True
    assert snapshot["manifest"]["packages"][0]["name"] == "a"
    assert snapshot["project_rev"] is None and snapshot["project_dirty"] is None


def test_capture_can_be_pointed_at_another_copy_of_the_project(tmp_path):
    exp = _project(tmp_path)
    copy = tmp_path / "restored"
    copy.mkdir()
    (copy / "lean-toolchain").write_text("leanprover/lean4:v4.32.2\n")

    snapshot = environment.capture(str(exp), {}, project_dir=str(copy))

    assert snapshot["project_dir"] == str(copy)
    assert snapshot["toolchain"] == "leanprover/lean4:v4.32.2"
    assert snapshot["manifest"] is None


def test_capture_prefers_the_project_toolchain_over_the_declared_one(tmp_path):
    exp = _project(tmp_path, toolchain="leanprover/lean4:v4.32.2")
    snapshot = environment.capture(str(exp), {"lean_toolchain": TOOLCHAIN})
    assert snapshot["toolchain"] == "leanprover/lean4:v4.32.2"
    assert snapshot["declared_toolchain"] == TOOLCHAIN


def test_capture_falls_back_to_the_declared_toolchain(tmp_path):
    exp = _project(tmp_path, toolchain=None)
    snapshot = environment.capture(str(exp), {"lean_toolchain": TOOLCHAIN})
    assert snapshot["project_toolchain"] is None
    assert snapshot["toolchain"] == TOOLCHAIN
    assert snapshot["pinned"] is True


def test_capture_without_a_project_or_declaration(tmp_path):
    snapshot = environment.capture(str(tmp_path), {})

    assert snapshot["toolchain"] == "unspecified"
    assert snapshot["pinned"] is False
    assert snapshot["project_dir"] is None
    assert snapshot["manifest"] is None


def test_capture_records_the_xlade_version(tmp_path, monkeypatch):
    monkeypatch.setattr(environment.metadata, "version", lambda name: "9.9.9")
    assert environment.capture(str(tmp_path), {})["xlade_version"] == "9.9.9"


def test_capture_survives_xlade_not_being_installed(tmp_path, monkeypatch):
    def not_installed(name):
        raise environment.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(environment.metadata, "version", not_installed)
    assert environment.capture(str(tmp_path), {})["xlade_version"] is None


def test_capture_output_is_json_serialisable(tmp_path):
    json.dumps(environment.capture(str(_project(tmp_path)), {"lean_toolchain": TOOLCHAIN}))


# --- comparing more cases ---------------------------------------------------------


def test_compare_reports_manifest_appearing():
    assert environment.compare(_snapshot(manifest=None), _snapshot()) == [
        "lake-manifest.json: was missing, now present"
    ]


def test_compare_two_missing_manifests_is_no_drift():
    assert environment.compare(_snapshot(manifest=None), _snapshot(manifest=None)) == []


def test_compare_ignores_the_package_list_when_the_hash_matches():
    now = _snapshot(manifest={"sha256": "aaa", "packages": []})
    assert environment.compare(_snapshot(), now) == []


def test_compare_unreadable_manifest_change_names_no_packages():
    recorded = _snapshot(manifest={"sha256": "x", "packages": [], "unreadable": True})
    now = _snapshot(manifest={"sha256": "y", "packages": [], "unreadable": True})
    assert environment.compare(recorded, now) == ["lake-manifest.json: contents changed"]


def test_compare_projects_that_never_had_a_project_directory_do_not_drift():
    assert environment.compare(_snapshot(project_dir=None), _snapshot(project_dir=None)) == []


def test_compare_revision_appearing_or_disappearing_is_drift():
    assert environment.compare(_snapshot(project_rev=None), _snapshot()) == ["project revision: none -> abcdef012345"]
    assert environment.compare(_snapshot(), _snapshot(project_rev=None)) == ["project revision: abcdef012345 -> none"]


def test_compare_tolerates_packages_without_names():
    recorded = _snapshot(manifest={"sha256": "a", "packages": [{"name": None, "rev": "1"}]})
    now = _snapshot(manifest={"sha256": "b", "packages": [{"name": "x", "rev": "2"}]})
    drift = environment.compare(recorded, now)
    assert "package None: removed" in drift
    assert "package x: added at 2" in drift


def test_compare_lists_every_kind_of_drift_at_once():
    now = _snapshot(toolchain="v4.32.2", project_rev="0" * 16, manifest=None)
    drift = environment.compare(_snapshot(), now)
    assert len(drift) == 3
    assert drift[0].startswith("toolchain:")
    assert drift[1].startswith("lake-manifest.json:")
    assert drift[2].startswith("project revision:")


# --- lakefiles and the host -------------------------------------------------------


def test_lakefiles_are_hashed_by_name(tmp_path):
    (tmp_path / "lakefile.toml").write_text('name = "x"\n')
    (tmp_path / "lakefile.lean").write_text("-- lean\n")

    assert environment.read_lakefiles(str(tmp_path)) == {
        "lakefile.lean": hashlib.sha256(b"-- lean\n").hexdigest(),
        "lakefile.toml": hashlib.sha256(b'name = "x"\n').hexdigest(),
    }


def test_a_project_without_lakefiles_has_none(tmp_path):
    assert environment.read_lakefiles(str(tmp_path)) == {}


def test_capture_records_the_lakefiles_and_the_host(tmp_path):
    exp = _project(tmp_path)
    (exp / "proj" / "lakefile.toml").write_text('name = "x"\n')

    snapshot = environment.capture(str(exp), {})

    assert list(snapshot["lakefiles"]) == ["lakefile.toml"]
    assert set(snapshot["host"]) == {"system", "machine", "libc"}
    json.dumps(snapshot)


def test_the_host_names_the_platform(monkeypatch):
    monkeypatch.setattr(environment.platform, "system", lambda: "Linux")
    monkeypatch.setattr(environment.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(environment.platform, "libc_ver", lambda: ("glibc", "2.39"))
    assert environment.read_host() == {"system": "Linux", "machine": "x86_64", "libc": "glibc 2.39"}


def test_the_host_without_a_known_libc_has_an_empty_one(monkeypatch):
    monkeypatch.setattr(environment.platform, "libc_ver", lambda: ("", ""))
    assert environment.read_host()["libc"] == ""


def test_compare_reports_a_changed_lakefile():
    recorded = _snapshot(lakefiles={"lakefile.toml": "a"})
    assert environment.compare(recorded, _snapshot(lakefiles={"lakefile.toml": "b"})) == [
        "lakefile.toml: contents changed"
    ]


def test_compare_reports_lakefiles_appearing_and_disappearing():
    drift = environment.compare(
        _snapshot(lakefiles={"lakefile.lean": "a"}), _snapshot(lakefiles={"lakefile.toml": "b"})
    )
    assert drift == ["lakefile.lean: was present, now missing", "lakefile.toml: was missing, now present"]


def test_compare_does_not_blame_a_run_recorded_before_lakefiles_were_captured():
    assert environment.compare(_snapshot(), _snapshot(lakefiles={"lakefile.toml": "b"})) == []


HOST = {"system": "Linux", "machine": "x86_64", "libc": "glibc 2.39"}


def test_the_same_host_has_no_differences():
    assert environment.host_differences(_snapshot(host=HOST), _snapshot(host=HOST)) == []


def test_host_differences_name_what_changed():
    now = _snapshot(host={**HOST, "machine": "aarch64", "libc": "glibc 2.35"})
    assert environment.host_differences(_snapshot(host=HOST), now) == [
        "machine: recorded x86_64, now aarch64",
        "libc: recorded glibc 2.39, now glibc 2.35",
    ]


def test_host_differences_can_call_the_two_snapshots_something_else():
    now = _snapshot(host={**HOST, "system": "Darwin"})
    assert environment.host_differences(_snapshot(host=HOST), now, names=("run A", "run B")) == [
        "system: run A Linux, run B Darwin"
    ]


def test_a_run_recorded_without_a_host_has_nothing_to_compare():
    assert environment.host_differences(_snapshot(), _snapshot(host=HOST)) == []
    assert environment.host_differences(_snapshot(host=HOST), _snapshot()) == []


# --- ensure_toolchain -------------------------------------------------------------


@pytest.fixture
def elan(monkeypatch):
    class Elan:
        listing = lean.LeanResult(success=True, returncode=0, stdout="")
        install = lean.LeanResult(success=True, returncode=0)
        installed = []

    state = Elan()
    state.installed = []

    def install(toolchain, passthrough=True):
        state.installed.append((toolchain, passthrough))
        return state.install

    monkeypatch.setattr(lean, "elan_toolchain_list", lambda passthrough=False: state.listing)
    monkeypatch.setattr(lean, "elan_install_toolchain", install)
    return state


def test_ensure_toolchain_present(elan):
    elan.listing = lean.LeanResult(success=True, returncode=0, stdout=f"{TOOLCHAIN} (default)\nother\n")
    assert environment.ensure_toolchain(TOOLCHAIN) == "present"
    assert elan.installed == []


def test_ensure_toolchain_installs_a_missing_one_showing_progress(elan):
    assert environment.ensure_toolchain(TOOLCHAIN) == "installed"
    assert elan.installed == [(TOOLCHAIN, True)]


def test_ensure_toolchain_does_not_mistake_the_empty_message_for_a_toolchain(elan):
    elan.listing = lean.LeanResult(success=True, returncode=0, stdout="no installed toolchains\n")
    assert environment.ensure_toolchain("no") == "installed"


def test_ensure_toolchain_reports_a_failed_install(elan):
    elan.install = lean.LeanResult(success=False, returncode=1)
    assert environment.ensure_toolchain(TOOLCHAIN) == "failed"


def test_ensure_toolchain_reports_missing_elan_without_trying_to_install(elan):
    elan.listing = lean.LeanResult(success=False, returncode=-1, stderr="elan not found on PATH")
    assert environment.ensure_toolchain(TOOLCHAIN) == "no-elan"
    assert elan.installed == []


def test_ensure_toolchain_installs_anyway_when_only_the_listing_failed(elan):
    # elan toolchain install is a no-op for a toolchain that is already there.
    elan.listing = lean.LeanResult(success=False, returncode=1, stderr="elan: something broke")
    assert environment.ensure_toolchain(TOOLCHAIN) == "installed"


# --- standalone Lean directory resolution -----------------------------------------


def test_is_standalone_lean_dir_distinguishes_projects_from_governed_experiments(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert environment.is_standalone_lean_dir(None) is False
    assert environment.is_standalone_lean_dir("") is False
    assert environment.is_standalone_lean_dir("missing-dir") is False

    plain = tmp_path / "plain"
    plain.mkdir()
    assert environment.is_standalone_lean_dir(str(plain)) is False

    ext = tmp_path / "ext_lean_pkg"
    ext.mkdir()
    (ext / "lakefile.toml").write_text('name = "ext"\n')
    assert environment.is_standalone_lean_dir(str(ext)) is True
    assert environment.is_standalone_lean_dir("ext_lean_pkg") is True

    # If a bare name collides with `experiments/<name>/experiment.toml`, governed ID wins;
    # an explicit relative path `./<name>` selects the standalone directory.
    (tmp_path / "experiments" / "exp-collide").mkdir(parents=True)
    (tmp_path / "experiments" / "exp-collide" / "experiment.toml").write_text('id = "EXP-C"\n')
    collide_dir = tmp_path / "exp-collide"
    collide_dir.mkdir()
    (collide_dir / "lean-toolchain").write_text("leanprover/lean4:v4.29.0\n")
    assert environment.is_standalone_lean_dir("exp-collide") is False
    assert environment.is_standalone_lean_dir("./exp-collide") is True


def test_normalize_target_and_resolve_standalone_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pkg = tmp_path / "sub" / "my_pkg"
    pkg.mkdir(parents=True)
    (pkg / "lean-toolchain").write_text("leanprover/lean4:v4.35.0\n")

    assert environment.normalize_target_before_enter("exp-008-formal-spec") == "exp-008-formal-spec"
    assert environment.normalize_target_before_enter("sub/my_pkg") == str(pkg)

    resolved = environment.resolve_standalone_dir("sub/my_pkg")
    assert resolved == {
        "label": "my_pkg",
        "project_dir": str(pkg),
        "mode": "standalone",
        "config": {"lean_toolchain": "leanprover/lean4:v4.35.0"},
        "exp_path": str(pkg),
        "is_standalone": True,
    }


def test_lakefile_defines_script_detects_plain_and_guillemet_declarations(tmp_path):
    assert environment.lakefile_defines_script(str(tmp_path), "enforceReview") is False

    (tmp_path / "lakefile.lean").write_text("import Lake\nopen Lake DSL\npackage foo\n")
    assert environment.lakefile_defines_script(str(tmp_path), "enforceReview") is False

    (tmp_path / "lakefile.lean").write_text("script enforceReview do\n  return 0\n")
    assert environment.lakefile_defines_script(str(tmp_path), "enforceReview") is True

    (tmp_path / "lakefile.lean").write_text("script «enforceReview» do\n  return 0\n")
    assert environment.lakefile_defines_script(str(tmp_path), "enforceReview") is True
