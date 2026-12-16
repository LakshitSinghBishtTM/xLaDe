import json
import shutil
import subprocess

import pytest

from xlade.cli import list_runs, rebuild
from xlade.cli import run as run_cli
from xlade.cli.exitcodes import ExitCode
from xlade.cli.main import dispatch
from xlade.core import environment, lean, runs

TOOLCHAIN = "leanprover/lean4:v4.29.0-rc8"
MANIFEST = {
    "version": "1.2.0",
    "packages": [
        {
            "name": "mathlib",
            "url": "https://github.com/leanprover-community/mathlib4",
            "rev": "a" * 40,
            "inputRev": "v4",
        },
        {"name": "aesop", "url": "https://github.com/leanprover-community/aesop", "rev": "b" * 40},
    ],
}


@pytest.fixture
def lean_workspace(initialized_project, isolated_home):
    """An initialised workspace with one script experiment wrapping a small Lake project."""
    (isolated_home / ".xlade").mkdir()
    (isolated_home / ".xlade" / "mode").write_text("experimental\n")

    exp = initialized_project / "experiments" / "exp-x"
    project = exp / "proj"
    project.mkdir(parents=True)
    (exp / "experiment.toml").write_text(
        'id = "EXP-X"\n'
        'name = "Rebuild Test"\n'
        'type = "script-policy"\n'
        'allowed_modes = ["experimental"]\n'
        f'lean_toolchain = "{TOOLCHAIN}"\n'
        'entry = "ok.sh"\n'
    )
    (initialized_project / "ok.sh").write_text("exit 0\n")
    (project / "lean-toolchain").write_text(TOOLCHAIN + "\n")
    (project / "lake-manifest.json").write_text(json.dumps(MANIFEST))
    return initialized_project


@pytest.fixture
def elan(monkeypatch):
    """Replace the elan wrappers; the test controls what is 'installed' and what happens on install."""

    class FakeElan:
        installed = ""
        listing = None
        install_ok = True
        installs = []

    fake = FakeElan()
    fake.installs = []

    def toolchain_list(passthrough=False):
        if fake.listing is not None:
            return fake.listing
        return lean.LeanResult(success=True, returncode=0, stdout=fake.installed)

    def install(toolchain, passthrough=True):
        fake.installs.append(toolchain)
        return lean.LeanResult(success=fake.install_ok, returncode=0 if fake.install_ok else 1)

    monkeypatch.setattr(lean, "elan_toolchain_list", toolchain_list)
    monkeypatch.setattr(lean, "elan_install_toolchain", install)
    return fake


def _only_run_id():
    (run_id,) = runs.list_ids()
    return run_id


# --- recording -----------------------------------------------------------------


def test_run_records_the_environment_from_the_project(lean_workspace):
    assert run_cli.run("exp-x") == ExitCode.OK

    record = runs.load(_only_run_id())
    env = record["environment"]
    assert record["experiment_id"] == "exp-x"
    assert record["status"] == "success"
    assert record["rebuilt_from"] is None
    assert env["toolchain"] == TOOLCHAIN
    assert env["project_toolchain"] == TOOLCHAIN
    assert env["pinned"] is True
    assert [p["name"] for p in env["manifest"]["packages"]] == ["mathlib", "aesop"]
    assert env["manifest"]["packages"][0]["rev"] == "a" * 40


def test_run_links_metrics_to_its_record(lean_workspace):
    run_cli.run("exp-x")

    metrics = json.loads((lean_workspace / ".xlade" / "metrics.json").read_text())
    assert metrics[0]["run_id"] == _only_run_id()


def test_run_uses_the_projects_toolchain_over_the_declared_one(lean_workspace, capsys):
    (lean_workspace / "experiments/exp-x/proj/lean-toolchain").write_text("leanprover/lean4:v4.32.2\n")

    run_cli.run("exp-x")

    assert runs.load(_only_run_id())["environment"]["toolchain"] == "leanprover/lean4:v4.32.2"
    out = capsys.readouterr().out
    assert "[warn]" in out
    assert "v4.32.2" in out


def test_run_without_a_lean_project_still_records(lean_workspace):
    (lean_workspace / "experiments/exp-x/proj/lean-toolchain").unlink()
    (lean_workspace / "experiments/exp-x/proj/lake-manifest.json").unlink()

    assert run_cli.run("exp-x") == ExitCode.OK

    env = runs.load(_only_run_id())["environment"]
    assert env["project_dir"] is None
    assert env["manifest"] is None
    assert env["toolchain"] == TOOLCHAIN


def test_capture_records_git_revision_and_dirty_state(lean_workspace):
    project = lean_workspace / "experiments/exp-x/proj"
    git = ["git", "-C", str(project), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
    head = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

    config = {"lean_toolchain": TOOLCHAIN}
    clean = environment.capture("experiments/exp-x", config)
    assert clean["project_rev"] == head
    assert clean["project_dirty"] is False

    (project / "extra.lean").write_text("-- edit\n")
    assert environment.capture("experiments/exp-x", config)["project_dirty"] is True


def test_project_inside_another_repo_has_no_revision_of_its_own(lean_workspace):
    assert environment.capture("experiments/exp-x", {"lean_toolchain": TOOLCHAIN})["project_rev"] is None


# --- rebuild -------------------------------------------------------------------


def test_rebuild_installs_the_recorded_toolchain_and_runs_again(lean_workspace, elan):
    run_cli.run("exp-x")
    first = _only_run_id()

    assert rebuild.run(first) == ExitCode.OK

    assert elan.installs == [TOOLCHAIN]
    second = runs.list_ids()[-1]
    assert second != first
    assert runs.load(second)["rebuilt_from"] == first


def test_rebuild_skips_install_when_toolchain_is_present(lean_workspace, elan):
    elan.installed = f"{TOOLCHAIN} (default)\n"
    run_cli.run("exp-x")

    assert rebuild.run(_only_run_id()) == ExitCode.OK
    assert elan.installs == []


def test_rebuild_stops_on_drift_and_changes_nothing(lean_workspace, elan, capsys):
    run_cli.run("exp-x")
    first = _only_run_id()
    changed = {**MANIFEST, "packages": [{**MANIFEST["packages"][0], "rev": "c" * 40}, MANIFEST["packages"][1]]}
    (lean_workspace / "experiments/exp-x/proj/lake-manifest.json").write_text(json.dumps(changed))

    assert rebuild.run(first) == ExitCode.ENVIRONMENT

    out = capsys.readouterr().out
    assert "package mathlib: aaaaaaaaaaaa -> cccccccccccc" in out
    assert elan.installs == []
    assert runs.list_ids() == [first]


def test_rebuild_force_runs_against_the_current_project(lean_workspace, elan):
    run_cli.run("exp-x")
    first = _only_run_id()
    (lean_workspace / "experiments/exp-x/proj/lean-toolchain").write_text("leanprover/lean4:v4.32.2\n")

    assert rebuild.run(first, force=True) == ExitCode.OK

    assert elan.installs == ["leanprover/lean4:v4.32.2"]
    assert len(runs.list_ids()) == 2


def test_rebuild_stops_when_a_lakefile_changed(lean_workspace, elan, capsys):
    project = lean_workspace / "experiments/exp-x/proj"
    (project / "lakefile.toml").write_text('name = "x"\n')
    run_cli.run("exp-x")
    first = _only_run_id()
    (project / "lakefile.toml").write_text('name = "y"\n')

    assert rebuild.run(first) == ExitCode.ENVIRONMENT

    assert "lakefile.toml: contents changed" in capsys.readouterr().out
    assert runs.list_ids() == [first]


def test_rebuild_warns_about_another_host_but_still_runs(lean_workspace, elan, monkeypatch, capsys):
    monkeypatch.setattr(
        environment, "read_host", lambda: {"system": "Linux", "machine": "x86_64", "libc": "glibc 2.39"}
    )
    run_cli.run("exp-x")
    monkeypatch.setattr(
        environment, "read_host", lambda: {"system": "Linux", "machine": "aarch64", "libc": "glibc 2.39"}
    )
    capsys.readouterr()

    assert rebuild.run(_only_run_id()) == ExitCode.OK

    assert "[warn]   host machine: recorded x86_64, now aarch64" in capsys.readouterr().out


def test_rebuild_never_modifies_the_project(lean_workspace, elan):
    project = lean_workspace / "experiments/exp-x/proj"
    run_cli.run("exp-x")
    before = {p.name: p.read_bytes() for p in project.iterdir()}

    rebuild.run(_only_run_id())

    assert {p.name: p.read_bytes() for p in project.iterdir()} == before


def test_rebuild_reports_missing_elan(lean_workspace, elan, capsys):
    elan.listing = lean.LeanResult(success=False, returncode=-1, stderr="elan not found on PATH")
    run_cli.run("exp-x")

    assert rebuild.run(_only_run_id()) == ExitCode.DEPENDENCY
    assert "elan not found" in capsys.readouterr().out
    assert elan.installs == []


def test_rebuild_reports_failed_install(lean_workspace, elan):
    elan.install_ok = False
    run_cli.run("exp-x")

    assert rebuild.run(_only_run_id()) == ExitCode.FAILURE
    assert len(runs.list_ids()) == 1


def test_rebuild_warns_when_toolchain_is_a_channel(lean_workspace, elan, capsys):
    (lean_workspace / "experiments/exp-x/proj/lean-toolchain").write_text("leanprover/lean4:stable\n")
    run_cli.run("exp-x")
    capsys.readouterr()

    assert rebuild.run(_only_run_id()) == ExitCode.OK

    assert elan.installs == []
    assert "moving channel" in capsys.readouterr().out


def test_rebuild_refuses_when_experiment_is_gone(lean_workspace, elan):
    run_cli.run("exp-x")
    run_id = _only_run_id()
    (lean_workspace / "experiments/exp-x/experiment.toml").unlink()

    assert rebuild.run(run_id) == ExitCode.ENVIRONMENT


def test_rebuild_unknown_run_is_a_usage_error(lean_workspace, elan):
    assert rebuild.run("20200101-000000") == ExitCode.USAGE


def test_rebuild_refuses_path_traversal(lean_workspace, elan):
    assert rebuild.run("../../etc/passwd") == ExitCode.USAGE


def test_rebuild_refuses_tampered_experiment_id(lean_workspace, elan):
    runs.save({"run_id": "20261209-031500", "experiment_id": "../x", "environment": {}})
    assert rebuild.run("20261209-031500") == ExitCode.CONFIG


def test_rebuild_needs_a_workspace(tmp_project, elan):
    assert rebuild.run("20261209-031500") == ExitCode.ENVIRONMENT


# --- restore -------------------------------------------------------------------


def _git(project, *args):
    result = subprocess.run(
        [
            "git",
            "-C",
            str(project),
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


@pytest.fixture
def git_workspace(lean_workspace):
    """The workspace, with its project under git and a script that reports where it built."""
    project = lean_workspace / "experiments/exp-x/proj"
    _git(project, "init", "-q")
    _git(project, "add", ".")
    _git(project, "commit", "-q", "-m", "first")
    (lean_workspace / "ok.sh").write_text(
        'echo "${XLADE_PROJECT_DIR:-live}" > seen-project-dir\n'
        'cat "${XLADE_PROJECT_DIR:-experiments/exp-x/proj}/lean-toolchain" > seen-toolchain\n'
    )
    return lean_workspace


def _move_project_on(workspace):
    """Commit a new toolchain to the project, so the recorded run has drifted."""
    project = workspace / "experiments/exp-x/proj"
    (project / "lean-toolchain").write_text("leanprover/lean4:v4.32.2\n")
    _git(project, "commit", "-q", "-am", "second")


def test_restore_builds_the_recorded_revision_after_the_project_moved_on(git_workspace, elan, capsys):
    workspace = git_workspace
    run_cli.run("exp-x")
    first = _only_run_id()
    recorded_rev = runs.load(first)["environment"]["project_rev"]
    _move_project_on(workspace)

    assert rebuild.run(first) == ExitCode.ENVIRONMENT
    assert "Use --restore" in capsys.readouterr().out

    assert rebuild.run(first, restore=True) == ExitCode.OK

    restored = workspace / ".xlade" / "restores" / first
    assert (workspace / "seen-project-dir").read_text().strip() == str(restored)
    assert (workspace / "seen-toolchain").read_text() == TOOLCHAIN + "\n"
    assert elan.installs == [TOOLCHAIN]
    assert _git(restored, "rev-parse", "HEAD") == recorded_rev

    second = runs.list_ids()[-1]
    environment_ = runs.load(second)["environment"]
    assert runs.load(second)["rebuilt_from"] == first
    assert environment_["project_dir"] == str(restored.relative_to(workspace))
    assert environment_["project_rev"] == recorded_rev


def test_restore_leaves_the_live_project_alone(git_workspace, elan):
    workspace = git_workspace
    run_cli.run("exp-x")
    _move_project_on(workspace)
    project = workspace / "experiments/exp-x/proj"
    head = _git(project, "rev-parse", "HEAD")

    rebuild.run(_only_run_id(), restore=True)

    assert _git(project, "rev-parse", "HEAD") == head
    assert _git(project, "status", "--porcelain") == ""
    assert (project / "lean-toolchain").read_text() == "leanprover/lean4:v4.32.2\n"


def test_restore_also_works_when_nothing_has_drifted(git_workspace, elan):
    run_cli.run("exp-x")

    assert rebuild.run(_only_run_id(), restore=True) == ExitCode.OK
    assert (git_workspace / "seen-project-dir").read_text().strip() != "live"


def test_a_plain_run_does_not_tell_the_script_where_to_build(git_workspace):
    run_cli.run("exp-x")
    assert (git_workspace / "seen-project-dir").read_text().strip() == "live"


def test_restoring_twice_starts_from_a_clean_copy_each_time(git_workspace, elan):
    run_cli.run("exp-x")
    first = _only_run_id()
    assert rebuild.run(first, restore=True) == ExitCode.OK
    (git_workspace / ".xlade" / "restores" / first / "leftover.txt").write_text("from the last build\n")

    assert rebuild.run(first, restore=True) == ExitCode.OK

    assert not (git_workspace / ".xlade" / "restores" / first / "leftover.txt").exists()


def test_restore_and_force_cannot_be_combined(git_workspace, elan, capsys):
    run_cli.run("exp-x")

    assert rebuild.run(_only_run_id(), force=True, restore=True) == ExitCode.USAGE
    assert "cannot be combined" in capsys.readouterr().out
    assert len(runs.list_ids()) == 1


def test_restore_needs_a_revision_the_run_recorded(lean_workspace, elan, capsys):
    run_cli.run("exp-x")  # the project is only a folder here, so no revision of its own

    assert rebuild.run(_only_run_id(), restore=True) == ExitCode.ENVIRONMENT
    assert "nothing to restore" in capsys.readouterr().out


def test_restore_refuses_an_entry_script_that_would_ignore_the_restored_copy(git_workspace, elan, capsys):
    (git_workspace / "ok.sh").write_text("exit 0\n")
    run_cli.run("exp-x")

    assert rebuild.run(_only_run_id(), restore=True) == ExitCode.CONFIG

    assert "XLADE_PROJECT_DIR" in capsys.readouterr().out
    assert not (git_workspace / ".xlade" / "restores").exists()
    assert elan.installs == []


def test_restore_needs_the_project_or_a_bundle_to_restore_from(git_workspace, elan, capsys):
    run_cli.run("exp-x")
    shutil.rmtree(git_workspace / "experiments/exp-x/proj")

    assert rebuild.run(_only_run_id(), restore=True) == ExitCode.ENVIRONMENT
    assert "not available to restore from" in capsys.readouterr().out


def test_restore_reports_a_revision_the_project_no_longer_has(git_workspace, elan, capsys):
    run_cli.run("exp-x")
    first = _only_run_id()
    record = runs.load(first)
    runs.save({**record, "environment": {**record["environment"], "project_rev": "f" * 40}})

    assert rebuild.run(first, restore=True) == ExitCode.ENVIRONMENT

    assert "Could not restore the project" in capsys.readouterr().out
    assert elan.installs == []


def test_restore_refuses_a_run_whose_uncommitted_changes_no_revision_can_restore(git_workspace, elan, capsys):
    (git_workspace / "experiments/exp-x/proj/lean-toolchain").write_text("leanprover/lean4:v4.32.2\n")
    run_cli.run("exp-x")
    first = _only_run_id()
    assert runs.load(first)["environment"]["project_dirty"] is True

    assert rebuild.run(first, restore=True) == ExitCode.ENVIRONMENT

    out = capsys.readouterr().out
    assert "[drift]  toolchain:" in out
    assert "uncommitted changes" in out
    assert elan.installs == []
    assert runs.list_ids() == [first]


def test_a_run_in_a_restored_copy_does_not_need_the_live_project_to_match(git_workspace, elan):
    """The live toolchain file is gone entirely; the restored revision still brings its own."""
    run_cli.run("exp-x")
    first = _only_run_id()
    (git_workspace / "experiments/exp-x/proj/lean-toolchain").unlink()

    assert rebuild.run(first, restore=True) == ExitCode.OK
    assert elan.installs == [TOOLCHAIN]


# --- commands ------------------------------------------------------------------


def test_list_runs_shows_recorded_runs(lean_workspace, capsys):
    run_cli.run("exp-x")
    capsys.readouterr()

    assert list_runs.run() == ExitCode.OK

    out = capsys.readouterr().out
    assert _only_run_id() in out
    assert "exp-x" in out
    assert TOOLCHAIN in out


def test_list_runs_when_empty(lean_workspace, capsys):
    assert list_runs.run() == ExitCode.OK
    assert "No runs recorded yet" in capsys.readouterr().out


def test_dispatch_rebuild_requires_a_run_id(lean_workspace):
    assert dispatch(["rebuild"]) == ExitCode.USAGE
    assert dispatch(["rebuild", "--force"]) == ExitCode.USAGE


def test_dispatch_rebuild_passes_the_flags_through(lean_workspace, elan, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        rebuild,
        "run",
        lambda run_id, force=False, restore=False: seen.update(id=run_id, force=force, restore=restore) or ExitCode.OK,
    )

    assert dispatch(["rebuild", "20261209-031500", "--force"]) == ExitCode.OK
    assert seen == {"id": "20261209-031500", "force": True, "restore": False}

    assert dispatch(["rebuild", "20261209-031500", "--restore"]) == ExitCode.OK
    assert seen == {"id": "20261209-031500", "force": False, "restore": True}


def test_dispatch_list_runs(lean_workspace):
    assert dispatch(["list", "runs"]) == ExitCode.OK
    assert dispatch(["list", "nonsense"]) == ExitCode.USAGE
