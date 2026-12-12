"""Places that must agree with each other: version numbers, documented exit codes, packaging metadata."""

import importlib
import re
import tomllib

from tests.helpers import REPO_ROOT
from xlade.cli import main
from xlade.cli.exitcodes import ExitCode

PYPROJECT = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())


def read(relative):
    return (REPO_ROOT / relative).read_text()


# --- versions -------------------------------------------------------------------------------


def test_the_version_is_the_same_everywhere():
    versions = {
        "pyproject.toml": PYPROJECT["project"]["version"],
        "xlade/cli/main.py": main.VERSION,
        "docs/version": read("docs/version").strip(),
        "CITATION.cff": re.search(r"^version:\s*'([^']+)'", read("CITATION.cff"), re.MULTILINE).group(1),
    }
    assert len(set(versions.values())) == 1, versions


def test_the_changelog_has_an_entry_for_the_current_version():
    assert f"## [{main.VERSION}]" in read("docs/changelog")


def test_the_cd_workflow_reads_the_version_from_docs_version():
    assert "cat docs/version" in read(".github/workflows/cd.yml")


# --- documentation vs code ------------------------------------------------------------------


def test_documented_exit_codes_match_the_enum():
    documented = {
        name: int(number) for number, name in re.findall(r"^- (\d+)\s+([A-Z_]+)\b", read("docs/exitcodes"), re.M)
    }
    assert documented == {code.name: code.value for code in ExitCode}


def test_the_documented_test_command_matches_what_ci_runs():
    command = "pytest tests/"
    for document in (".github/workflows/tests.yml", "README.md", "CONTRIBUTING"):
        assert command in read(document), f"{document} does not mention '{command}'"


def test_the_readme_project_structure_lists_the_test_suite():
    assert "tests/" in read("README.md")


# --- packaging ------------------------------------------------------------------------------


def test_the_console_script_points_at_a_real_function():
    target = PYPROJECT["project"]["scripts"]["xlade"]
    module, function = target.split(":")
    assert callable(getattr(importlib.import_module(module), function))
    assert target == "xlade.cli.main:main"


def test_the_error_rule_files_the_package_ships_exist():
    patterns = PYPROJECT["tool"]["setuptools"]["package-data"]["tools.errors"]
    assert sorted(patterns) == ["*.sql", "*.sqlite3"]
    for pattern in patterns:
        assert list((REPO_ROOT / "tools" / "errors").glob(pattern)), f"nothing matches {pattern}"


def test_every_test_layer_is_a_registered_marker():
    registered = {marker.split(":")[0] for marker in PYPROJECT["tool"]["pytest"]["ini_options"]["markers"]}
    assert {"unit", "integration", "system", "static", "slow"} <= registered


def test_the_formatters_target_the_python_the_project_requires():
    assert PYPROJECT["project"]["requires-python"] == ">=3.14"
    assert PYPROJECT["tool"]["black"]["target-version"] == ["py314"]


def test_workspace_state_is_never_committed():
    ignored = read(".gitignore").split()
    assert ".xlade/" in ignored and "__pycache__/" in ignored
