"""xlade.core.restore against real git repositories and bundles."""

import subprocess

import pytest

from xlade.core import restore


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


@pytest.fixture
def project(tmp_path):
    """A repository with two commits, returned as (path, first commit, second commit)."""
    repo = tmp_path / "project"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "lean-toolchain").write_text("leanprover/lean4:v4.29.0\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "first")
    first = git(repo, "rev-parse", "HEAD")
    (repo / "lean-toolchain").write_text("leanprover/lean4:v4.32.2\n")
    git(repo, "commit", "-q", "-am", "second")
    return repo, first, git(repo, "rev-parse", "HEAD")


def test_an_older_revision_is_checked_out_in_its_own_directory(project, tmp_path):
    repo, first, second = project
    dest = tmp_path / "restored"

    assert restore.project_at(str(repo), first, str(dest)) is None

    assert (dest / "lean-toolchain").read_text() == "leanprover/lean4:v4.29.0\n"
    assert git(dest, "rev-parse", "HEAD") == first
    assert git(dest, "branch", "--show-current") == ""  # detached


def test_the_project_itself_is_left_exactly_as_it_was(project, tmp_path):
    repo, first, second = project

    restore.project_at(str(repo), first, str(tmp_path / "restored"))

    assert git(repo, "rev-parse", "HEAD") == second
    assert git(repo, "status", "--porcelain") == ""
    assert (repo / "lean-toolchain").read_text() == "leanprover/lean4:v4.32.2\n"
    assert git(repo, "worktree", "list").count("\n") == 0  # nothing was added to the project's git data


def test_a_second_restore_replaces_the_first(project, tmp_path):
    repo, first, second = project
    dest = tmp_path / "restored"
    restore.project_at(str(repo), second, str(dest))
    (dest / "leftover.txt").write_text("from the last build\n")

    assert restore.project_at(str(repo), first, str(dest)) is None

    assert not (dest / "leftover.txt").exists()
    assert git(dest, "rev-parse", "HEAD") == first


def test_a_revision_the_project_does_not_have_is_reported(project, tmp_path):
    repo, first, second = project
    problem = restore.project_at(str(repo), "f" * 40, str(tmp_path / "restored"))
    assert problem and "f" * 40 in problem


def test_a_directory_that_is_not_a_repository_is_reported(tmp_path):
    (tmp_path / "plain").mkdir()
    assert restore.project_at(str(tmp_path / "plain"), "a" * 40, str(tmp_path / "restored"))


def test_a_git_bundle_restores_like_a_checkout(project, tmp_path):
    repo, first, second = project
    bundle = tmp_path / "project.bundle"
    git(repo, "bundle", "create", str(bundle), "HEAD")

    assert restore.project_at(str(bundle), first, str(tmp_path / "restored")) is None

    assert (tmp_path / "restored" / "lean-toolchain").read_text() == "leanprover/lean4:v4.29.0\n"
