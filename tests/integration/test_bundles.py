"""xlade export and xlade import against real git, including a run carried into a fresh workspace."""

import os
import shutil
import subprocess
import tarfile

import pytest

from xlade.cli import export_run, import_run, rebuild
from xlade.cli import run as run_cli
from xlade.cli.exitcodes import ExitCode
from xlade.cli.main import dispatch
from xlade.core import restore, runs

TOOLCHAIN = "leanprover/lean4:v4.29.0"

SCRIPT = (
    'echo "${XLADE_PROJECT_DIR:-live}" > seen-project-dir\n'
    'cat "${XLADE_PROJECT_DIR:-experiments/exp-x/proj}/lean-toolchain" > seen-toolchain\n'
)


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


def build_workspace(root, with_project=True):
    """An initialised workspace holding exp-x, whose project is a git repository."""
    (root / ".xlade").mkdir(parents=True)
    (root / ".xlade" / "experiments.lock").write_text("# Locked experiments\n")
    (root / ".xlade" / "last-run").write_text("none\n")
    exp = root / "experiments" / "exp-x"
    exp.mkdir(parents=True)
    (exp / "experiment.toml").write_text(
        'id = "EXP-X"\nname = "Bundle Test"\ntype = "script-policy"\nallowed_modes = ["experimental"]\n'
        f'lean_toolchain = "{TOOLCHAIN}"\nentry = "ok.sh"\n'
    )
    (root / "ok.sh").write_text(SCRIPT)
    if with_project:
        project = exp / "proj"
        project.mkdir()
        (project / "lean-toolchain").write_text(TOOLCHAIN + "\n")
        (project / "lake-manifest.json").write_text('{"packages": []}')
        git(project, "init", "-q")
        git(project, "add", ".")
        git(project, "commit", "-q", "-m", "first")
    return root


@pytest.fixture
def source(tmp_project, set_mode, elan):
    """A workspace with one recorded run whose project has since moved on, as (path, run id, revision)."""
    set_mode("experimental")
    elan.installed = f"{TOOLCHAIN}\n"
    build_workspace(tmp_project)
    run_cli.run("exp-x")
    (run_id,) = runs.list_ids()
    revision = runs.load(run_id)["environment"]["project_rev"]
    project = tmp_project / "experiments/exp-x/proj"
    (project / "lean-toolchain").write_text("leanprover/lean4:v4.32.2\n")
    git(project, "commit", "-q", "-am", "second")
    return tmp_project, run_id, revision


def members(path):
    with tarfile.open(path) as tar:
        return tar.getnames()


def output(capsys):
    return capsys.readouterr().out


# --- export ----------------------------------------------------------------------------------


def test_export_packs_the_record_and_the_project_at_its_recorded_revision(source, capsys):
    workspace, run_id, revision = source

    assert export_run.run(run_id) == ExitCode.OK

    assert members(workspace / f"{run_id}.tar") == ["run.json", "project.bundle"]
    out = output(capsys)
    assert f"Exported run:        {run_id}" in out and "included, as a git bundle" in out


def test_the_exported_project_is_the_recorded_revision_not_the_current_one(source, tmp_path):
    workspace, run_id, revision = source
    export_run.run(run_id, str(tmp_path / "out.tar"))

    from xlade.core import bundle

    bundle.read(str(tmp_path / "out.tar"), str(tmp_path / "project.bundle"))
    assert restore.project_at(str(tmp_path / "project.bundle"), revision, str(tmp_path / "copy")) is None

    assert (tmp_path / "copy" / "lean-toolchain").read_text() == TOOLCHAIN + "\n"
    assert git(tmp_path / "copy", "rev-parse", "HEAD") == revision


def test_export_goes_to_the_file_asked_for(source, tmp_path):
    workspace, run_id, revision = source

    assert export_run.run(run_id, str(tmp_path / "elsewhere.tar")) == ExitCode.OK

    assert (tmp_path / "elsewhere.tar").is_file()
    assert not (workspace / f"{run_id}.tar").exists()


def test_export_never_overwrites_a_file(source, capsys):
    workspace, run_id, revision = source
    (workspace / "taken.tar").write_text("precious\n")

    assert export_run.run(run_id, "taken.tar") == ExitCode.USAGE

    assert (workspace / "taken.tar").read_text() == "precious\n"
    assert "already exists" in output(capsys)


def test_export_leaves_the_project_and_the_workspace_state_as_they_were(source):
    workspace, run_id, revision = source
    project = workspace / "experiments/exp-x/proj"
    head = git(project, "rev-parse", "HEAD")
    state_before = sorted(os.listdir(workspace / ".xlade"))

    export_run.run(run_id)

    assert git(project, "rev-parse", "HEAD") == head
    assert git(project, "status", "--porcelain") == ""
    assert sorted(os.listdir(workspace / ".xlade")) == state_before  # no scratch directory left behind


def test_export_without_a_recorded_revision_carries_only_the_record(tmp_project, set_mode, elan, capsys):
    set_mode("experimental")
    build_workspace(tmp_project)
    shutil.rmtree(tmp_project / "experiments/exp-x/proj/.git")  # the project is just a folder now
    run_cli.run("exp-x")
    (run_id,) = runs.list_ids()
    capsys.readouterr()

    assert export_run.run(run_id) == ExitCode.OK

    assert members(tmp_project / f"{run_id}.tar") == ["run.json"]
    out = output(capsys)
    assert "recorded no project revision" in out and "Project:             not included" in out


def test_export_without_the_project_carries_only_the_record(source, capsys):
    workspace, run_id, revision = source
    shutil.rmtree(workspace / "experiments/exp-x/proj")

    assert export_run.run(run_id) == ExitCode.OK

    assert members(workspace / f"{run_id}.tar") == ["run.json"]
    assert "project is not available" in output(capsys)


def test_export_reports_a_revision_the_project_no_longer_has(source, capsys):
    workspace, run_id, revision = source
    record = runs.load(run_id)
    runs.save({**record, "environment": {**record["environment"], "project_rev": "f" * 40}})

    assert export_run.run(run_id) == ExitCode.ENVIRONMENT

    assert "Could not bundle the project" in output(capsys)
    assert not (workspace / f"{run_id}.tar").exists()


def test_export_of_an_unknown_run_is_a_usage_error(source, capsys):
    assert export_run.run("20200101-000000") == ExitCode.USAGE
    assert export_run.run("../../etc/passwd") == ExitCode.USAGE


def test_export_of_an_incomplete_record_is_a_config_error(source):
    workspace, run_id, revision = source
    runs.save({"run_id": "20261209-031500", "experiment_id": "exp-x"})

    assert export_run.run("20261209-031500") == ExitCode.CONFIG


def test_export_needs_a_workspace(tmp_project):
    assert export_run.run("20261209-031500") == ExitCode.ENVIRONMENT


# --- import, and rebuilding what was imported ---------------------------------------------------


@pytest.fixture
def elsewhere(tmp_path):
    """A second, fresh workspace that has the experiment but no copy of the project."""
    return build_workspace(tmp_path / "elsewhere", with_project=False)


def test_an_imported_run_can_be_restored_in_a_workspace_without_the_project(
    source, elsewhere, elan, monkeypatch, capsys
):
    workspace, run_id, revision = source
    export_run.run(run_id, str(elsewhere.parent / "run.tar"))
    recorded = runs.load(run_id)
    monkeypatch.chdir(elsewhere)

    assert import_run.run(str(elsewhere.parent / "run.tar")) == ExitCode.OK

    assert runs.load(run_id) == recorded
    assert (elsewhere / ".xlade/bundles" / f"{run_id}.bundle").is_file()
    assert f"xlade rebuild {run_id} --restore" in output(capsys)

    assert rebuild.run(run_id, restore=True) == ExitCode.OK

    restored = elsewhere / ".xlade" / "restores" / run_id
    assert (elsewhere / "seen-project-dir").read_text().strip() == str(restored)
    assert (elsewhere / "seen-toolchain").read_text() == TOOLCHAIN + "\n"
    assert git(restored, "rev-parse", "HEAD") == revision
    assert runs.load(runs.list_ids()[-1])["rebuilt_from"] == run_id


def test_a_run_is_imported_as_it_was_recorded_and_not_changed_in_the_source(source, elsewhere, monkeypatch):
    workspace, run_id, revision = source
    export_run.run(run_id, str(elsewhere.parent / "run.tar"))
    before = (workspace / ".xlade/runs" / f"{run_id}.json").read_bytes()
    monkeypatch.chdir(elsewhere)

    import_run.run(str(elsewhere.parent / "run.tar"))

    assert (workspace / ".xlade/runs" / f"{run_id}.json").read_bytes() == before


def test_an_imported_run_can_be_exported_again_with_the_same_project(source, elsewhere, monkeypatch, tmp_path):
    workspace, run_id, revision = source
    export_run.run(run_id, str(tmp_path / "first.tar"))
    monkeypatch.chdir(elsewhere)
    import_run.run(str(tmp_path / "first.tar"))

    assert export_run.run(run_id, str(tmp_path / "second.tar")) == ExitCode.OK

    assert members(tmp_path / "second.tar") == ["run.json", "project.bundle"]
    with tarfile.open(tmp_path / "first.tar") as first, tarfile.open(tmp_path / "second.tar") as second:
        assert first.extractfile("project.bundle").read() == second.extractfile("project.bundle").read()


def test_a_run_without_a_project_imports_and_says_how_to_rebuild_it(source, elsewhere, monkeypatch, capsys):
    workspace, run_id, revision = source
    shutil.rmtree(workspace / "experiments/exp-x/proj")
    export_run.run(run_id, str(elsewhere.parent / "run.tar"))
    monkeypatch.chdir(elsewhere)
    capsys.readouterr()

    assert import_run.run(str(elsewhere.parent / "run.tar")) == ExitCode.OK

    out = output(capsys)
    assert "Project:             not included" in out
    assert f"xlade rebuild {run_id}\n" in out
    assert not (elsewhere / ".xlade" / "bundles").exists()


def test_import_warns_when_the_experiment_is_missing_and_that_builds_run_the_projects_code(
    source, elsewhere, monkeypatch, capsys
):
    workspace, run_id, revision = source
    export_run.run(run_id, str(elsewhere.parent / "run.tar"))
    shutil.rmtree(elsewhere / "experiments" / "exp-x")
    monkeypatch.chdir(elsewhere)
    capsys.readouterr()

    assert import_run.run(str(elsewhere.parent / "run.tar")) == ExitCode.OK

    out = output(capsys)
    assert "Experiment exp-x is not in experiments/ here" in out
    assert "Only import bundles you trust" in out


def test_a_run_that_is_already_recorded_is_not_imported_again(source, capsys):
    workspace, run_id, revision = source
    export_run.run(run_id, str(workspace / "again.tar"))
    before = (workspace / ".xlade/runs" / f"{run_id}.json").read_bytes()

    assert import_run.run("again.tar") == ExitCode.USAGE

    assert f"Run {run_id} is already recorded here" in output(capsys)
    assert (workspace / ".xlade/runs" / f"{run_id}.json").read_bytes() == before
    assert not (workspace / ".xlade" / "bundles").exists()


def test_a_file_that_is_not_a_bundle_imports_nothing(elsewhere, monkeypatch, capsys):
    monkeypatch.chdir(elsewhere)
    (elsewhere / "notes.txt").write_text("not a bundle\n")

    assert import_run.run("notes.txt") == ExitCode.USAGE

    assert "not a run bundle" in output(capsys)
    assert runs.list_ids() == []
    assert sorted(os.listdir(elsewhere / ".xlade")) == ["experiments.lock", "last-run"]


def test_a_missing_file_is_a_usage_error(elsewhere, monkeypatch, capsys):
    monkeypatch.chdir(elsewhere)

    assert import_run.run("nothing.tar") == ExitCode.USAGE
    assert "File not found" in output(capsys)


@pytest.mark.parametrize(
    ("record", "message"),
    [
        ({"run_id": "../../evil", "experiment_id": "exp-x", "environment": {}}, "run id is not valid"),
        ({"run_id": "20261209-031500", "experiment_id": "../x", "environment": {}}, "experiment id is not valid"),
        ({"run_id": "20261209-031500", "experiment_id": "", "environment": {}}, "experiment id is not valid"),
        ({"run_id": "20261209-031500", "experiment_id": "exp-x"}, "incomplete"),
        ({"experiment_id": "exp-x", "environment": {}}, "run id is not valid"),
    ],
)
def test_a_bundle_with_a_bad_record_imports_nothing(record, message, elsewhere, monkeypatch, capsys):
    from xlade.core import bundle

    bundle.create(str(elsewhere / "bad.tar"), record)
    monkeypatch.chdir(elsewhere)

    assert import_run.run("bad.tar") == ExitCode.CONFIG

    assert message in output(capsys)
    assert runs.list_ids() == []
    assert not (elsewhere / ".xlade" / "bundles").exists()


def test_import_needs_a_workspace(tmp_project):
    assert import_run.run("run.tar") == ExitCode.ENVIRONMENT


# --- through the command line ---------------------------------------------------------------------


def test_file_names_are_taken_relative_to_where_the_command_was_typed(source, monkeypatch):
    workspace, run_id, revision = source
    (workspace / "deeper").mkdir()
    monkeypatch.chdir(workspace / "deeper")

    assert dispatch(["export", run_id, "out.tar"]) == ExitCode.OK

    assert (workspace / "deeper" / "out.tar").is_file()
    assert not (workspace / "out.tar").exists()


def test_import_finds_its_file_from_a_subdirectory_too(source, elsewhere, monkeypatch, tmp_path):
    workspace, run_id, revision = source
    export_run.run(run_id, str(tmp_path / "run.tar"))
    (elsewhere / "deeper").mkdir()
    shutil.copy(tmp_path / "run.tar", elsewhere / "deeper" / "run.tar")
    monkeypatch.chdir(elsewhere / "deeper")

    assert dispatch(["import", "run.tar"]) == ExitCode.OK

    assert runs.list_ids() == [run_id]


@pytest.mark.parametrize("args", [["export"], ["export", "a", "b", "c"], ["import"], ["import", "a", "b"]])
def test_the_commands_check_their_arguments(args, source):
    assert dispatch(args) == ExitCode.USAGE


def test_export_passes_recorded_toolchain_and_falls_back_to_restored_checkout_for_terms(
    source, elsewhere, monkeypatch, tmp_path
):
    import gzip

    workspace, run_id, revision = source
    # Delete live project directory after first exporting so only the bundle checkout exists in `elsewhere`
    export_run.run(run_id, str(tmp_path / "seed.tar"))
    monkeypatch.chdir(elsewhere)
    import_run.run(str(tmp_path / "seed.tar"))

    seen_audit = []
    seen_terms = []

    def fake_audit(project_dir, toolchain=None, build_if_missing=False, **kw):
        seen_audit.append((os.path.isdir(project_dir), toolchain, build_if_missing))
        return {"capsule_schema": 1, "sound": True, "axioms": [], "trust_hazards": [], "theorems": []}

    def fake_export_terms(project_dir, out_ndjson_path=None, source_toolchain=None, build_if_missing=False):
        seen_terms.append((os.path.isdir(project_dir), source_toolchain, build_if_missing))
        with gzip.open(out_ndjson_path, "wb") as gz:
            gz.write(b'{"in":0}\n')
        return {"exported": True, "raw_manifest_tsv": "THM\tTiny.t\t0\t\n"}

    monkeypatch.setattr(export_run.audit, "audit_project", fake_audit)
    monkeypatch.setattr(export_run.replay, "export_project_terms", fake_export_terms)

    full_tar = tmp_path / "full.tar"
    assert export_run.run(run_id, str(full_tar), include_capsule=True, include_terms=True) == ExitCode.OK
    assert seen_audit == [(True, TOOLCHAIN, True)]
    assert seen_terms == [(True, TOOLCHAIN, True)]
    assert set(members(full_tar)) == {
        "run.json",
        "project.bundle",
        "capsule.json",
        "terms.ndjson.gz",
        "terms.manifest.tsv",
    }
