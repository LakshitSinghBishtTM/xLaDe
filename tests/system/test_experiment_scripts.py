"""The shell scripts behind the experiments, run with bash against fake projects and a fake lake."""

import shutil

import pytest

from tests.helpers import REPO_ROOT, SYSTEM_PATH

SCRIPTS = REPO_ROOT / "scripts" / "experiments"

EXP004 = "experiments/exp-004-project-proof-1/exp-004-project-proof-1"
EXP005 = "experiments/exp-005-lean4-courses/lean4-courses"
EXP006 = "experiments/exp-006-teorth-analysis/analysis"
EXP007 = "experiments/exp-007-and-or/proof"


@pytest.fixture
def script(cli):
    """Run scripts/experiments/<name> from the project directory; path puts fake tools first."""

    def run(name, path=None, env=None):
        return cli.invoke(["bash", SCRIPTS / name], path=path, env=env)

    return run


def make_project(root, relative, files=("lakefile.lean",)):
    project = root / relative
    project.mkdir(parents=True)
    for name in files:
        (project / name).write_text("")
    return project


def no_real_lake():
    if shutil.which("lake", path=SYSTEM_PATH):
        pytest.skip("a real lake is installed in the hermetic PATH")


# --- every script ---------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(p.name for p in SCRIPTS.glob("*.sh")))
def test_script_has_valid_bash_syntax(cli, name):
    assert cli.invoke(["bash", "-n", SCRIPTS / name]).returncode == 0


# --- EXP-004 and EXP-005: lake build in a submodule --------------------------------------


BUILD_SCRIPTS = [
    ("run-exp-004.sh", EXP004, "EXP-004"),
    ("run-exp-005.sh", EXP005, "EXP-005"),
]


@pytest.mark.parametrize(("name", "project", "title"), BUILD_SCRIPTS)
def test_build_script_stops_when_the_submodule_is_missing(script, name, project, title):
    result = script(name)

    assert result.returncode == 1
    assert title in result.stdout
    assert "[error]" in result.stdout and "git submodule update --init --recursive" in result.stdout


@pytest.mark.parametrize(("name", "project", "title"), BUILD_SCRIPTS)
def test_build_script_stops_when_the_submodule_is_empty(script, tmp_project, name, project, title):
    (tmp_project / project).mkdir(parents=True)

    result = script(name)

    assert result.returncode == 1
    assert "[error]" in result.stdout and "git submodule update --init --recursive" in result.stdout


@pytest.mark.parametrize(("name", "project", "title"), BUILD_SCRIPTS)
def test_build_script_passes_when_lake_build_succeeds(script, tmp_project, fake_bin, name, project, title):
    make_project(tmp_project, project)
    fake_bin.add("lake", "echo 'Build completed successfully'")

    result = script(name, path=fake_bin.path)

    assert result.returncode == 0
    assert "[pass]" in result.stdout
    assert "  Build completed successfully" in result.stdout
    assert fake_bin.calls("lake") == [(str(tmp_project / project), "build")]


@pytest.mark.parametrize(("name", "project", "title"), BUILD_SCRIPTS)
def test_build_script_builds_the_project_xlade_names_instead_of_its_own(
    script, tmp_project, fake_bin, name, project, title
):
    make_project(tmp_project, project)  # the live checkout, which must be left alone
    restored = make_project(tmp_project, ".xlade/restores/20261209-031500")
    fake_bin.add("lake", "exit 0")

    result = script(name, path=fake_bin.path, env={"XLADE_PROJECT_DIR": str(restored)})

    assert result.returncode == 0
    assert fake_bin.calls("lake") == [(str(restored), "build")]


@pytest.mark.parametrize(("name", "project", "title"), BUILD_SCRIPTS)
def test_failed_build_shows_lakes_output_and_keeps_its_exit_code(script, tmp_project, fake_bin, name, project, title):
    make_project(tmp_project, project)
    fake_bin.add("lake", "echo 'compiling Main'\necho 'error: build failed' >&2\nexit 3")

    result = script(name, path=fake_bin.path)

    assert result.returncode == 3
    assert "  compiling Main" in result.stdout
    assert "  error: build failed" in result.stdout
    assert "[fail]   lake build failed." in result.stdout
    assert "[pass]" not in result.stdout


@pytest.mark.parametrize(("name", "project", "title"), BUILD_SCRIPTS)
def test_build_script_reads_the_elan_environment_from_home(
    script, tmp_project, isolated_home, fake_bin, name, project, title
):
    # Python subprocesses do not inherit the shell profile, so the script sources ~/.elan/env itself.
    no_real_lake()
    make_project(tmp_project, project)
    fake_bin.add("lake", "exit 0")
    (isolated_home / ".elan").mkdir()
    (isolated_home / ".elan" / "env").write_text(f'export PATH="{fake_bin.path}:$PATH"\n')

    assert script(name).returncode == 0
    assert len(fake_bin.calls("lake")) == 1


# --- EXP-006: build.sh in the analysis project ------------------------------------------


def test_exp006_fails_without_its_project(script):
    assert script("run-exp-006.sh").returncode != 0


def test_exp006_runs_build_sh_and_passes(script, tmp_project):
    project = make_project(tmp_project, EXP006, files=())
    (project / "build.sh").write_text("#!/bin/bash\necho 'built it'\n")
    (project / "build.sh").chmod(0o755)

    result = script("run-exp-006.sh")

    assert result.returncode == 0
    assert "  built it" in result.stdout and "[pass]   build.sh succeeded." in result.stdout


def test_exp006_builds_the_project_xlade_names_instead_of_its_own(script, tmp_project):
    live = make_project(tmp_project, EXP006, files=())
    (live / "build.sh").write_text("#!/bin/bash\necho 'built the live project'\n")
    (live / "build.sh").chmod(0o755)
    restored = make_project(tmp_project, ".xlade/restores/20261209-031500", files=())
    (restored / "build.sh").write_text("#!/bin/bash\necho 'built the restored copy'\n")
    (restored / "build.sh").chmod(0o755)

    result = script("run-exp-006.sh", env={"XLADE_PROJECT_DIR": str(restored)})

    assert result.returncode == 0
    assert "built the restored copy" in result.stdout
    assert "built the live project" not in result.stdout


def test_exp006_reports_a_failed_build_and_keeps_its_exit_code(script, tmp_project):
    project = make_project(tmp_project, EXP006, files=())
    (project / "build.sh").write_text("#!/bin/bash\necho 'sorry found'\nexit 4\n")
    (project / "build.sh").chmod(0o755)

    result = script("run-exp-006.sh")

    assert result.returncode == 4
    assert "[fail]   build.sh failed." in result.stdout
    assert "sorry found" in result.stdout


def test_exp006_wraps_long_build_lines(script, tmp_project):
    project = make_project(tmp_project, EXP006, files=())
    (project / "build.sh").write_text("#!/bin/bash\nprintf 'word %.0s' {1..60}\necho\n")
    (project / "build.sh").chmod(0o755)

    result = script("run-exp-006.sh")

    assert all(len(line) <= 102 for line in result.stdout.splitlines())


# --- EXP-007: two statements ---------------------------------------------------------------


FAKE_LAKE_007 = """
case "$*" in
  "exe cache get") echo "cache ok" ;;
  "env lean true_statement.lean") echo "true ok" ;;
  "env lean false_statement.lean") {false_behaviour} ;;
esac
"""


def lake_007(fake_bin, false_behaviour="echo 'false ok'", cache_exit=0):
    body = FAKE_LAKE_007.replace("{false_behaviour}", false_behaviour)
    if cache_exit:
        body = f'if [ "$*" = "exe cache get" ]; then echo "no network"; exit {cache_exit}; fi\n' + body
    fake_bin.add("lake", body)


def test_exp007_fails_without_its_project(script):
    assert script("run-exp-007.sh").returncode != 0


def test_exp007_passes_when_both_files_type_check(script, tmp_project, fake_bin):
    make_project(tmp_project, EXP007, files=())
    lake_007(fake_bin)

    result = script("run-exp-007.sh", path=fake_bin.path)

    assert result.returncode == 0
    assert "[pass]  true_statement.lean" in result.stdout
    assert "[pass]  false_statement.lean" in result.stdout
    assert [args for _, args in fake_bin.calls("lake")] == [
        "exe cache get",
        "env lean true_statement.lean",
        "env lean false_statement.lean",
    ]
    assert all(cwd == str(tmp_project / EXP007) for cwd, _ in fake_bin.calls("lake"))


def test_exp007_fails_if_either_file_does_not_type_check_but_still_tries_both(script, tmp_project, fake_bin):
    make_project(tmp_project, EXP007, files=())
    lake_007(fake_bin, false_behaviour="echo 'error: type mismatch'; exit 1")

    result = script("run-exp-007.sh", path=fake_bin.path)

    assert result.returncode == 1
    assert "[pass]  true_statement.lean" in result.stdout
    assert "[fail]  false_statement.lean" in result.stdout
    assert "    error: type mismatch" in result.stdout
    assert "one or more files failed to type-check" in result.stdout


def test_exp007_stops_when_the_cache_cannot_be_fetched(script, tmp_project, fake_bin):
    make_project(tmp_project, EXP007, files=())
    lake_007(fake_bin, cache_exit=5)

    result = script("run-exp-007.sh", path=fake_bin.path)

    assert result.returncode == 5
    assert "[fail]   lake exe cache get failed." in result.stdout
    assert [args for _, args in fake_bin.calls("lake")] == ["exe cache get"]


# --- EXP-002: deprecated ---------------------------------------------------------------------


def test_exp002_only_prints_a_deprecation_notice(script):
    result = script("check-kernel.sh")
    assert result.returncode == 0
    assert "deprecated" in result.stdout
