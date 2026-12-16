"""xlade.core.restore with git faked: which commands run, and what is refused before git sees it."""

import os
import subprocess

import pytest

from xlade.core import restore

REVISION = "a" * 40
RUN_ID = "20261209-031500"


@pytest.fixture
def git(monkeypatch):
    """Fake subprocess.run. Records each command; queue results in .results, or set .raises."""

    class Git:
        calls = []
        results = []
        raises = None

    fake = Git()
    fake.calls = []
    fake.results = []

    def run(command, **kwargs):
        fake.calls.append(command)
        if fake.raises is not None:
            raise fake.raises
        return fake.results.pop(0) if fake.results else subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(restore.subprocess, "run", run)
    return fake


def failed(stderr):
    return subprocess.CompletedProcess([], 128, stdout="", stderr=stderr)


# --- where things live ----------------------------------------------------------------


def test_restored_copies_and_bundles_live_in_the_workspace_state():
    assert restore.restore_dir(RUN_ID) == os.path.join(".xlade", "restores", RUN_ID)
    assert restore.bundle_path(RUN_ID) == os.path.join(".xlade", "bundles", f"{RUN_ID}.bundle")


def test_an_imported_bundle_is_preferred_over_the_project_checkout(tmp_project):
    (tmp_project / "proj" / ".git").mkdir(parents=True)
    (tmp_project / ".xlade" / "bundles").mkdir(parents=True)
    (tmp_project / ".xlade" / "bundles" / f"{RUN_ID}.bundle").write_text("")

    assert restore.source_for(RUN_ID, "proj") == restore.bundle_path(RUN_ID)


def test_the_project_checkout_is_the_source_when_there_is_no_bundle(tmp_project):
    (tmp_project / "proj" / ".git").mkdir(parents=True)
    assert restore.source_for(RUN_ID, "proj") == "proj"


def test_a_submodule_checkout_counts_because_its_git_is_a_file(tmp_project):
    (tmp_project / "proj").mkdir()
    (tmp_project / "proj" / ".git").write_text("gitdir: ../.git/modules/proj\n")
    assert restore.source_for(RUN_ID, "proj") == "proj"


@pytest.mark.parametrize("project_dir", [None, "", "proj", "missing"])
def test_without_a_bundle_or_a_checkout_there_is_no_source(project_dir, tmp_project):
    (tmp_project / "proj").mkdir()  # a folder that is not a git checkout
    assert restore.source_for(RUN_ID, project_dir) is None


# --- what is refused before git runs ----------------------------------------------------


@pytest.mark.parametrize(
    "revision",
    ["", "main", "HEAD", "abc123", "--upload-pack=x", "-b", "A" * 40, "a" * 39, "a" * 41, "a" * 40 + "\n", "g" * 40],
)
def test_anything_but_a_full_commit_id_is_refused(revision, git, tmp_project):
    assert restore.project_at("proj", revision, "dest") == f"not a commit id: {revision}"
    assert git.calls == []


@pytest.mark.parametrize("revision", ["a" * 40, "0123456789abcdef" * 4])
def test_sha1_and_sha256_commit_ids_are_accepted(revision, git, tmp_project):
    assert restore.project_at("proj", revision, "dest") is None


# --- what runs ----------------------------------------------------------------------------


def test_the_revision_is_cloned_without_a_checkout_and_then_checked_out_detached(git, tmp_project):
    assert restore.project_at("proj", REVISION, "out/dest") is None

    source, dest = str(tmp_project / "proj"), str(tmp_project / "out" / "dest")
    assert git.calls == [
        ["git", "clone", "--quiet", "--no-checkout", "--", source, dest],
        ["git", "-C", dest, "checkout", "--quiet", "--detach", REVISION],
    ]


def test_the_parent_of_the_destination_is_created(git, tmp_project):
    restore.project_at("proj", REVISION, ".xlade/restores/x")
    assert (tmp_project / ".xlade" / "restores").is_dir()


def test_what_was_at_the_destination_is_removed_first(git, tmp_project):
    (tmp_project / "dest").mkdir()
    (tmp_project / "dest" / "stale.txt").write_text("old\n")

    restore.project_at("proj", REVISION, "dest")

    assert not (tmp_project / "dest" / "stale.txt").exists()


def test_a_failed_clone_stops_there_and_reports_git_s_last_line(git, tmp_project):
    git.results = [failed("Cloning into 'dest'...\nfatal: repository 'proj' does not exist\n")]

    assert restore.project_at("proj", REVISION, "dest") == "fatal: repository 'proj' does not exist"
    assert len(git.calls) == 1


def test_a_failed_checkout_is_reported(git, tmp_project):
    git.results = [subprocess.CompletedProcess([], 0, stdout="", stderr=""), failed("fatal: reference is not a tree\n")]

    assert restore.project_at("proj", REVISION, "dest") == "fatal: reference is not a tree"


def test_git_failing_without_a_message_still_gets_one(git, tmp_project):
    git.results = [failed("")]
    assert restore.project_at("proj", REVISION, "dest") == "git failed"


def test_git_taking_too_long_is_reported(git, tmp_project):
    git.raises = subprocess.TimeoutExpired("git", 600)
    assert restore.project_at("proj", REVISION, "dest") == "git took too long"


def test_git_that_cannot_run_is_reported(git, tmp_project):
    git.raises = FileNotFoundError("git")
    assert restore.project_at("proj", REVISION, "dest") == "git could not be run"
