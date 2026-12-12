"""scripts/experiments/check-doc-coverage.sh (EXP-003): every experiment and mode needs a README.md."""

import shutil

import pytest

from tests.helpers import REPO_ROOT

SCRIPT = REPO_ROOT / "scripts" / "experiments" / "check-doc-coverage.sh"


@pytest.fixture
def repo(tmp_project):
    """A minimal repository that passes the check."""
    for name in ["exp-001", "exp-002"]:
        (tmp_project / "experiments" / name).mkdir(parents=True)
        (tmp_project / "experiments" / name / "README.md").write_text(f"# {name}\n")
    for name in ["onboarding", "experimental", "stable"]:
        (tmp_project / "modes" / name).mkdir(parents=True)
        (tmp_project / "modes" / name / "README.md").write_text(f"# {name}\n")
    return tmp_project


@pytest.fixture
def check(cli):
    return lambda cwd=None: cli.invoke(["bash", SCRIPT], cwd=cwd)


def test_a_complete_repository_passes(repo, check):
    result = check()
    assert result.returncode == 0
    assert "[pass]   All documentation checks passed." in result.stdout
    assert result.stdout.count("[ok]") == 5


def test_an_experiment_without_a_readme_fails(repo, check):
    (repo / "experiments" / "exp-003").mkdir()

    result = check()

    assert result.returncode == 1
    assert "[error]  Missing README.md in experiment: experiments/exp-003/" in result.stdout
    assert "1 documentation issue(s) found." in result.stdout


def test_a_mode_without_a_readme_fails(repo, check):
    (repo / "modes" / "broken").mkdir()

    result = check()

    assert result.returncode == 1
    assert "Missing README.md in mode: modes/broken/" in result.stdout


def test_every_problem_is_counted(repo, check):
    (repo / "experiments" / "exp-003").mkdir()
    (repo / "experiments" / "exp-004").mkdir()
    (repo / "modes" / "broken").mkdir()

    result = check()

    assert result.returncode == 1
    assert "3 documentation issue(s) found." in result.stdout


def test_directories_with_a_dot_in_their_name_are_not_experiments(repo, check):
    (repo / "experiments" / "metrics.d").mkdir()
    assert check().returncode == 0


def test_plain_files_next_to_experiments_are_ignored(repo, check):
    (repo / "experiments" / "README").write_text("overview\n")
    (repo / "modes" / "README").write_text("overview\n")
    assert check().returncode == 0


def test_a_readme_with_another_name_does_not_count(repo, check):
    (repo / "experiments" / "exp-001" / "README.md").rename(repo / "experiments" / "exp-001" / "readme.txt")
    assert check().returncode == 1


@pytest.mark.parametrize("missing", ["experiments", "modes"])
def test_a_missing_top_level_directory_fails(repo, check, missing):
    shutil.rmtree(repo / missing)

    result = check()

    assert result.returncode == 1
    assert f"[error]  {missing}/ directory not found" in result.stdout


def test_the_real_repository_passes_its_own_check(check):
    result = check(cwd=REPO_ROOT)
    assert result.returncode == 0, f"xLaDe fails its own documentation check:\n{result.stdout}"
