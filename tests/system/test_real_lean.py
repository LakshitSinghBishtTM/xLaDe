"""
The whole tool against real Lean: a tiny pinned project that is built, drifts, is restored, checked and carried away.

Needs elan on PATH, and installs the toolchain below on demand; without elan every test here is skipped.
"""

import os
import re
import shutil
import subprocess

import pytest

from tests.helpers import write_script
from xlade.cli.exitcodes import ExitCode
from xlade.core import environment

TOOLCHAIN = "leanprover/lean4:v4.29.0"

ELAN = shutil.which("elan")
# xlade runs with a throwaway HOME, so it has to be told where elan really lives.
ELAN_HOME = os.environ.get("ELAN_HOME") or os.path.join(os.path.expanduser("~"), ".elan")

pytestmark = [pytest.mark.slow, pytest.mark.skipif(ELAN is None, reason="elan is not installed")]

GOOD = "theorem tiny : 1 + 1 = 2 := rfl\n"
BROKEN = "theorem tiny : 1 + 1 = 3 := rfl\n"

BUILD_SCRIPT = """\
set -e
PROJECT_DIR="${XLADE_PROJECT_DIR:-experiments/exp-tiny/tiny}"
cd "$PROJECT_DIR"
lake build
"""

EXPERIMENT = f"""\
id = "EXP-TINY"
name = "Tiny"
type = "script-policy"
allowed_modes = ["experimental"]
lean_toolchain = "{TOOLCHAIN}"
entry = "scripts/build-tiny.sh"
"""


@pytest.fixture(scope="module", autouse=True)
def toolchain():
    outcome = environment.ensure_toolchain(TOOLCHAIN)
    if outcome not in ("present", "installed"):
        pytest.skip(f"{TOOLCHAIN} is not available: {outcome}")


@pytest.fixture
def xlade(cli):
    """Run the real program, with real elan and lake on its PATH."""
    path = f"{os.path.join(ELAN_HOME, 'bin')}:{os.path.dirname(ELAN)}"

    def run(*args, cwd=None):
        return cli.run(*args, cwd=cwd, path=path, env={"ELAN_HOME": ELAN_HOME})

    run.path = path
    return run


def git(repo, *args):
    result = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def make_workspace(root, xlade, with_project=True):
    """An initialised workspace with the tiny experiment, and its project as a git repository if asked."""
    exp = root / "experiments" / "exp-tiny"
    exp.mkdir(parents=True)
    (exp / "experiment.toml").write_text(EXPERIMENT)
    write_script(root / "scripts" / "build-tiny.sh", BUILD_SCRIPT)
    assert xlade("init", cwd=root).returncode == 0
    assert xlade("mode", "experimental", cwd=root).returncode == 0
    if not with_project:
        return None

    project = exp / "tiny"
    project.mkdir()
    (project / "lean-toolchain").write_text(TOOLCHAIN + "\n")
    (project / "lakefile.toml").write_text('name = "tiny"\ndefaultTargets = ["Tiny"]\n\n[[lean_lib]]\nname = "Tiny"\n')
    (project / "Tiny.lean").write_text(GOOD)
    (project / ".gitignore").write_text(".lake/\n")
    # Lake writes lake-manifest.json on the first build; real projects commit it, so this one does too.
    built = subprocess.run(
        ["lake", "build"],
        cwd=project,
        capture_output=True,
        text=True,
        env={**os.environ, "ELAN_HOME": ELAN_HOME},
    )
    assert built.returncode == 0, built.stdout + built.stderr
    git(project, "init", "-q")
    git(project, "add", ".")
    git(project, "commit", "-q", "-m", "tiny project")
    return project


def commit_source(project, source, message):
    (project / "Tiny.lean").write_text(source)
    git(project, "commit", "-q", "-am", message)


def run_ids(root):
    return sorted(name.removesuffix(".json") for name in os.listdir(root / ".xlade" / "runs"))


@pytest.fixture
def tiny(tmp_project, xlade):
    return tmp_project, make_workspace(tmp_project, xlade)


# --- run, drift and restore ----------------------------------------------------------------------


def test_a_real_run_is_recorded_and_rebuilds_with_nothing_changed(tiny, xlade):
    root, project = tiny

    first = xlade("run", "exp-tiny")
    assert first.returncode == ExitCode.OK, first.stdout
    assert "Build completed successfully" in first.stdout

    (run_id,) = run_ids(root)
    again = xlade("rebuild", run_id)
    assert again.returncode == ExitCode.OK, again.stdout
    assert f"Toolchain {TOOLCHAIN}: present" in again.stdout
    assert len(run_ids(root)) == 2


def test_a_project_that_moved_on_is_refused_and_then_rebuilt_as_it_was(tiny, xlade):
    root, project = tiny
    assert xlade("run", "exp-tiny").returncode == 0
    (run_id,) = run_ids(root)
    recorded_rev = git(project, "rev-parse", "HEAD")
    commit_source(project, BROKEN, "break it")
    live_head = git(project, "rev-parse", "HEAD")

    refused = xlade("rebuild", run_id)
    assert refused.returncode == ExitCode.ENVIRONMENT
    assert "[drift]  project revision:" in refused.stdout and "--restore" in refused.stdout

    restored = xlade("rebuild", run_id, "--restore")
    assert restored.returncode == ExitCode.OK, restored.stdout
    assert "Build completed successfully" in restored.stdout

    copy = root / ".xlade" / "restores" / run_id
    assert git(copy, "rev-parse", "HEAD") == recorded_rev
    assert (copy / "Tiny.lean").read_text() == GOOD
    assert git(project, "rev-parse", "HEAD") == live_head  # the live project is the broken one, untouched
    assert (project / "Tiny.lean").read_text() == BROKEN


# --- diff and check ------------------------------------------------------------------------------


def test_diff_shows_what_changed_between_a_passing_and_a_failing_run(tiny, xlade):
    root, project = tiny
    assert xlade("run", "exp-tiny").returncode == 0
    commit_source(project, BROKEN, "break it")
    assert xlade("run", "exp-tiny").returncode == ExitCode.FAILURE
    passing, failing = run_ids(root)

    result = xlade("diff", passing, failing)

    assert result.returncode == ExitCode.OK
    assert "[diff]   status: success -> failed" in result.stdout
    assert "[diff]   project revision:" in result.stdout
    assert "toolchain" not in result.stdout


def test_check_passes_a_good_project_and_shows_lakes_error_for_a_broken_one(tiny, xlade):
    root, project = tiny

    good = xlade("check", "exp-tiny", "v4.29.0")
    assert good.returncode == ExitCode.OK, good.stdout
    assert f"[pass]   {TOOLCHAIN}" in good.stdout

    commit_source(project, BROKEN, "break it")
    bad = xlade("check", "exp-tiny", "v4.29.0")
    assert bad.returncode == ExitCode.FAILURE
    assert f"[fail]   {TOOLCHAIN}" in bad.stdout
    assert re.search(r"error: .*Tiny\.lean", bad.stdout)
    assert f"First failure: {TOOLCHAIN}" in bad.stdout
    assert run_ids_or_none(root) == []


def run_ids_or_none(root):
    """Checking records nothing, so there may not even be a runs directory."""
    return run_ids(root) if (root / ".xlade" / "runs").is_dir() else []


# --- carrying a run away -------------------------------------------------------------------------


def test_an_exported_run_is_rebuilt_in_a_workspace_that_has_no_copy_of_the_project(tiny, xlade, tmp_path):
    root, project = tiny
    assert xlade("run", "exp-tiny").returncode == 0
    (run_id,) = run_ids(root)
    commit_source(project, BROKEN, "break it")

    exported = xlade("export", run_id, str(tmp_path / "run.tar"))
    assert exported.returncode == ExitCode.OK, exported.stdout

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    make_workspace(elsewhere, xlade, with_project=False)
    assert not (elsewhere / "experiments" / "exp-tiny" / "tiny").exists()

    imported = xlade("import", str(tmp_path / "run.tar"), cwd=elsewhere)
    assert imported.returncode == ExitCode.OK, imported.stdout

    rebuilt = xlade("rebuild", run_id, "--restore", cwd=elsewhere)
    assert rebuilt.returncode == ExitCode.OK, rebuilt.stdout
    assert "Build completed successfully" in rebuilt.stdout

    imported_id, rebuilt_id = run_ids(elsewhere)
    assert imported_id == run_id
    same = xlade("diff", imported_id, rebuilt_id, cwd=elsewhere)
    assert "[same]   Both runs used the same environment." in same.stdout


# --- semantic audit, Type-IV silent mortality, and chaos fragility --------------------------------


def test_audit_passes_sound_proof_and_catches_silent_custom_axiom_that_lake_accepts(tiny, xlade):
    root, project = tiny
    assert xlade("run", "exp-tiny", "--audit").returncode == ExitCode.OK

    clean_audit = xlade("audit", "exp-tiny")
    assert clean_audit.returncode == ExitCode.OK, clean_audit.stdout
    assert "Status: sound" in clean_audit.stdout
    assert "[pass] leanchecker" in clean_audit.stdout

    # Type-IV Silent Mortality: lake build exits 0, yet a custom false axiom was smuggled in!
    smuggled = "axiom cheat : 1 + 1 = 3\ntheorem tiny : 1 + 1 = 3 := cheat\n"
    commit_source(project, smuggled, "smuggle custom axiom")
    assert xlade("run", "exp-tiny", "--audit").returncode == ExitCode.OK

    flagged = xlade("audit", "exp-tiny")
    assert flagged.returncode == ExitCode.FAILURE
    assert "custom_axiom:cheat" in flagged.stdout
    assert "Status: unsound" in flagged.stdout

    first_id, second_id = run_ids(root)
    semantic_diff = xlade("diff", first_id, second_id)
    assert "[diff]   semantic axiom added: cheat" in semantic_diff.stdout
    assert "[diff]   semantic statement changed: tiny" in semantic_diff.stdout


def test_fragility_runs_virtual_sysroot_chaos_probes_without_touching_project(tiny, xlade):
    root, project = tiny
    head_before = git(project, "rev-parse", "HEAD")

    frag = xlade("fragility", "exp-tiny")
    assert frag.returncode == ExitCode.OK, frag.stdout
    assert "Proof Fragility Index (PFI):" in frag.stdout
    assert git(project, "rev-parse", "HEAD") == head_before
    assert git(project, "status", "--porcelain") == ""


def test_cross_version_kernel_replay_resurrects_type_i_surface_broken_proof(tiny, xlade, tmp_path):
    """
    A tactic script that compiles under v4.29.0 (`simp only [Bool.and_eq_true]`
    making no progress -> warning in v4.29.0) fails `lake build` under v4.35.0
    (`error: simp made no progress`), yet `xlade replay` exports the raw CIC
    proof term from v4.29.0 and verifies it directly inside v4.35.0's kernel!
    """
    import json as _json

    target_dir = os.path.join(ELAN_HOME, "toolchains", "leanprover--lean4---v4.35.0")
    if not os.path.isdir(target_dir):
        pytest.skip("leanprover/lean4:v4.35.0 is not installed in ELAN_HOME")

    root, project = tiny
    type_i_source = (
        "theorem survived_in_kernel (xs : List Bool)\n"
        "    (h : xs.all (fun x => let y := x; y && true) = true)\n"
        "    (b : Bool) (hb : b ∈ xs) : b = true := by\n"
        "  simp only [Bool.and_eq_true, List.all_eq_true] at h\n"
        "  have h2 := h b hb\n"
        "  simp only [Bool.and_eq_true] at h2\n"
        "  exact h2.1\n"
    )
    commit_source(project, type_i_source, "simp tactic broken on v4.35 surface elaborator")
    assert xlade("run", "exp-tiny").returncode == ExitCode.OK

    res = xlade(
        "replay",
        "exp-tiny",
        "--from",
        "v4.29.0",
        "--to",
        "v4.35.0",
        "--external",
        "--json",
    )
    assert res.returncode == ExitCode.OK, res.stdout + res.stderr
    data = _json.loads(res.stdout)
    assert data["target_surface_builds"] is False
    assert data["modes"]["overlay"]["passed"] is True
    assert data["modes"]["bridged"]["passed"] is True
    assert data["modes"]["foundation"]["passed"] is True
    assert data["mortality_diagnosis"].startswith("Type-I")
    if data["external_checkers"].get("nanoda_rust", {}).get("available"):
        assert data["external_checkers"]["nanoda_rust"]["passed"] is True

    # Also verify `xlade export --capsule --terms` -> `xlade import` -> `xlade replay --archive`
    (run_id,) = run_ids(root)
    tar_file = tmp_path / "with_terms.tar"
    exp_out = xlade("export", run_id, str(tar_file), "--capsule", "--terms")
    assert exp_out.returncode == ExitCode.OK, exp_out.stdout

    elsewhere = tmp_path / "elsewhere_replay"
    elsewhere.mkdir()
    make_workspace(elsewhere, xlade, with_project=False)
    imp_out = xlade("import", str(tar_file), cwd=elsewhere)
    assert imp_out.returncode == ExitCode.OK, imp_out.stdout

    archived_terms = elsewhere / ".xlade" / "terms" / f"{run_id}.ndjson.gz"
    assert archived_terms.is_file()
    rep_arch = xlade(
        "replay",
        "--archive",
        str(archived_terms),
        "--to",
        "v4.35.0",
        "--mode",
        "overlay",
        cwd=elsewhere,
    )
    assert rep_arch.returncode == ExitCode.OK, rep_arch.stdout
    assert "Status: verified" in rep_arch.stdout

    rep_by_run = xlade(
        "replay",
        "--run",
        run_id,
        "--to",
        "v4.35.0",
        "--mode",
        "overlay",
        cwd=elsewhere,
    )
    assert rep_by_run.returncode == ExitCode.OK, rep_by_run.stdout
    assert "Status: verified" in rep_by_run.stdout


def test_standalone_lean_directory_audits_and_profiles_fragility_without_workspace_init(xlade, tmp_path):
    import json as _json

    standalone = tmp_path / "standalone_real_pkg"
    standalone.mkdir()
    (standalone / "lean-toolchain").write_text(TOOLCHAIN + "\n")
    # Omit `defaultTargets` deliberately to verify automatic `[[lean_lib]]` target building
    (standalone / "lakefile.toml").write_text('name = "standalone_real_pkg"\n\n[[lean_lib]]\nname = "Solo"\n')
    (standalone / "Solo.lean").write_text("theorem solo_refl (k : Nat) : k + 0 = k := rfl\n")

    aud = xlade("audit", str(standalone), "--json", cwd=tmp_path)
    assert aud.returncode == ExitCode.OK, aud.stdout + aud.stderr
    capsule = _json.loads(aud.stdout)
    assert capsule["sound"] is True
    assert capsule["counts"]["user_theorems"] == 1
    assert "Solo" in capsule["modules"]
    assert not (standalone / ".xlade").exists()
    assert not (tmp_path / ".xlade").exists()

    frag = xlade("fragility", str(standalone), "--static-only", "--json", cwd=tmp_path)
    assert frag.returncode == ExitCode.OK, frag.stdout + frag.stderr
    f_data = _json.loads(frag.stdout)
    assert f_data["declarations"] == 1
    assert f_data["risk_tier"] == "LOW"
