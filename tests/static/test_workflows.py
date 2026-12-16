"""Security and consistency rules for .github/workflows, checked on the text so no YAML parser is needed."""

import re

import pytest

from tests.helpers import REPO_ROOT

WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
WORKFLOWS = sorted(WORKFLOWS_DIR.glob("*.yml"))
IDS = [path.stem for path in WORKFLOWS]
MIRRORS = ["mirror", "sourceforge"]


def text_of(name):
    return (WORKFLOWS_DIR / f"{name}.yml").read_text()


def steps_of(text):
    """The workflow split at each `- name:` / `- uses:` list item."""
    return re.split(r"\n\s+- (?=name:|uses:)", text)


def top_level_block(text, key):
    match = re.search(rf"^{key}:[ ]*\n((?:[ ]+.*\n|\n)*)", text, re.MULTILINE)
    return match.group(1) if match else None


def test_the_expected_workflows_exist():
    assert set(IDS) == {"cd", "ci", "formatting", "lean", "mirror", "pypi", "sourceforge", "tests"}


@pytest.mark.parametrize("path", WORKFLOWS, ids=IDS)
def test_every_action_is_pinned_to_a_full_commit_sha(path):
    for action, ref in re.findall(r"uses:\s*([^\s@]+)@(\S+)", path.read_text()):
        assert re.fullmatch(r"[0-9a-f]{40}", ref), f"{path.name}: {action}@{ref} is not pinned to a commit"


@pytest.mark.parametrize("path", WORKFLOWS, ids=IDS)
def test_pinned_actions_say_which_release_they_are(path):
    for line in path.read_text().splitlines():
        if "uses:" in line and "@" in line:
            assert re.search(r"# v\d", line), f"{path.name}: no version comment on: {line.strip()}"


@pytest.mark.parametrize("path", WORKFLOWS, ids=IDS)
def test_default_token_permissions_are_read_only(path):
    block = top_level_block(path.read_text(), "permissions")
    assert block is not None, f"{path.name} does not declare permissions"
    assert block.split() == ["contents:", "read"]


def test_write_access_is_granted_per_job_and_only_where_needed():
    granted = {
        path.stem: sorted(re.findall(r"^\s{4}permissions:\n\s{6}(\S+: write)", path.read_text(), re.MULTILINE))
        for path in WORKFLOWS
    }
    assert granted == {
        "cd": ["contents: write"],
        "ci": [],
        "formatting": [],
        "lean": [],
        "mirror": [],
        "pypi": ["id-token: write"],
        "sourceforge": [],
        "tests": [],
    }


@pytest.mark.parametrize("path", WORKFLOWS, ids=IDS)
def test_pull_request_target_is_never_used(path):
    assert "pull_request_target" not in path.read_text()


@pytest.mark.parametrize("path", WORKFLOWS, ids=IDS)
def test_checkouts_do_not_keep_the_token_in_git_config(path):
    for step in steps_of(path.read_text()):
        if "actions/checkout@" in step:
            assert "persist-credentials: false" in step, f"{path.name}: a checkout keeps credentials"


@pytest.mark.parametrize("path", WORKFLOWS, ids=IDS)
def test_secrets_are_only_handed_to_steps_through_env(path):
    for line in path.read_text().splitlines():
        if "secrets." in line:
            assert re.fullmatch(r"\s+[A-Z_]+: \$\{\{ secrets\.[A-Z_]+ \}\}", line), f"{path.name}: {line.strip()}"


# --- the mirrors -----------------------------------------------------------------------


@pytest.mark.parametrize("name", MIRRORS)
def test_credentialed_mirrors_only_run_for_main(name):
    """Mirror tokens must not be available to feature-branch runs."""
    text = text_of(name)

    assert "push:\n    branches: [main]" in text
    assert "workflow_dispatch:" in text
    for trigger in ("pull_request", "create:", "delete:", "schedule:"):
        assert f"\n  {trigger}" not in text, f"{name} must not trigger on {trigger}"
    assert "if: github.ref == 'refs/heads/main'" in text


@pytest.mark.parametrize("name", MIRRORS)
def test_mirror_secrets_live_in_the_protected_environment(name):
    assert "environment: mirrors" in text_of(name)


def test_the_git_mirror_uses_every_provider_token_and_drops_pull_request_refs():
    text = text_of("mirror")
    for secret in ("GITLAB_TOKEN", "CODEBERG_TOKEN", "BITBUCKET_TOKEN", "GITEA_TOKEN"):
        assert f"{secret}: ${{{{ secrets.{secret} }}}}" in text
    assert "refs/pull/" in text and "git update-ref -d" in text
    assert text.count("git push --mirror") == 4


def test_one_failing_mirror_does_not_stop_the_others():
    pushes = re.findall(r"- name: Push to .*\n\s+if: (.*)", text_of("mirror"))
    assert len(pushes) == 4
    assert all("!cancelled()" in condition for condition in pushes)


def test_sourceforge_mirror_pushes_main_without_force_after_verifying_the_host_key():
    text = text_of("sourceforge")

    assert "ref: refs/heads/main" in text
    assert "git push sourceforge HEAD:main" in text
    assert "--force" not in text and " -f " not in text
    assert "StrictHostKeyChecking=yes" in text
    assert text.index("SHA256:") < text.index("git push sourceforge")


# --- the pipelines ------------------------------------------------------------------------


def test_tests_workflow_runs_the_whole_suite_on_pull_requests_and_main():
    text = text_of("tests")
    assert "pull_request:" in text and "branches: [ main ]" in text
    assert "pytest tests/" in text
    assert "pip install -e ." in text


def test_formatting_workflow_runs_the_three_checkers_the_contributing_guide_names():
    text = text_of("formatting")
    for command in ("isort --check-only .", "black --check .", "flake8 ."):
        assert command in text


def test_lean_workflow_tests_on_every_change_and_runs_the_long_experiments_only_on_a_schedule():
    text = text_of("lean")
    assert "pull_request:" in text and "branches: [ main ]" in text
    assert "schedule:\n    - cron:" in text

    quick, long = text.split("\n  experiments:\n")
    assert "if: github.event_name != 'schedule'" in quick
    assert "tests/system/test_real_lean.py" in quick and "tests/integration/test_elan_real.py" in quick
    assert "if: github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'" in long
    assert "submodules: recursive" in long


def test_the_scheduled_experiments_are_real_ones_and_the_matrix_reaches_the_shell_through_env():
    text = text_of("lean")
    (listed,) = re.findall(r"experiment: \[(.*)\]", text)

    for name in listed.split(", "):
        assert (REPO_ROOT / "experiments" / name / "experiment.toml").is_file(), f"{name} is not an experiment"
    assert 'xlade run "$EXPERIMENT"' in text
    assert "run: xlade run ${{" not in text and 'run "${{' not in text


@pytest.mark.parametrize("name", ["cd", "pypi"])
def test_release_workflows_only_run_for_version_tags(name):
    text = text_of(name)
    assert "tags:\n      - 'v*'" in text
    assert "branches:" not in text and "pull_request" not in text


def test_pypi_publishing_uses_trusted_publishing_not_a_token():
    text = text_of("pypi")
    assert "id-token: write" in text
    assert "secrets." not in text and "password:" not in text
    assert "twine check" in text


def test_every_workflow_uses_the_python_version_the_project_requires():
    requires = re.search(r'requires-python = ">=([\d.]+)"', (REPO_ROOT / "pyproject.toml").read_text()).group(1)
    for path in WORKFLOWS:
        for version in re.findall(r'python-version: "([\d.]+)"', path.read_text()):
            assert version == requires, f"{path.name} uses Python {version}, the project requires {requires}"


def test_dependabot_keeps_the_pinned_actions_current():
    config = (REPO_ROOT / ".github" / "dependabot.yml").read_text()
    assert 'package-ecosystem: "github-actions"' in config
