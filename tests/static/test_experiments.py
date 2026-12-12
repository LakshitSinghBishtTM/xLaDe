"""Every experiment descriptor, checked against the schema, .gitmodules and the scripts that run it."""

import configparser
import tomllib

import pytest

from tests.helpers import REPO_ROOT
from xlade.core import environment

EXPERIMENTS = REPO_ROOT / "experiments"
DIRECTORIES = sorted(path for path in EXPERIMENTS.iterdir() if (path / "experiment.toml").is_file())
IDS = [path.name for path in DIRECTORIES]

REQUIRED = ["id", "name", "type", "status", "allowed_modes", "lean_toolchain", "entry"]
TYPES = {"script-policy", "lean-policy"}
STATUSES = {"draft", "active", "abandoned", "promoted"}
MODES = {"experimental", "stable", "onboarding"}


def load(directory):
    with open(directory / "experiment.toml", "rb") as f:
        return tomllib.load(f)


def project_field(config, key):
    """Descriptors keep project_* either at the top level or under [setup]."""
    return config.get(key) or config.get("setup", {}).get(key)


def submodules():
    parser = configparser.ConfigParser()
    parser.read(REPO_ROOT / ".gitmodules")
    return {parser[section]["path"]: parser[section]["url"].removesuffix(".git") for section in parser.sections()}


def test_experiments_exist_and_ids_are_unique():
    assert DIRECTORIES
    ids = [load(directory)["id"] for directory in DIRECTORIES]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("directory", DIRECTORIES, ids=IDS)
class TestDescriptor:
    def test_has_the_required_fields(self, directory):
        missing = [key for key in REQUIRED if key not in load(directory)]
        assert not missing, f"{directory.name} lacks {missing}"

    def test_id_matches_the_directory_name(self, directory):
        number = "-".join(directory.name.split("-")[:2]).upper()
        assert load(directory)["id"] == number

    def test_type_status_and_modes_are_known_values(self, directory):
        config = load(directory)
        assert config["type"] in TYPES
        assert config["status"] in STATUSES
        assert config["allowed_modes"] and set(config["allowed_modes"]) <= MODES

    def test_toolchain_is_a_channel_or_a_pinned_version(self, directory):
        toolchain = load(directory)["lean_toolchain"]
        assert toolchain == "leanprover/lean4:stable" or environment.is_pinned(toolchain), toolchain

    def test_has_a_readme(self, directory):
        assert (directory / "README.md").is_file()

    def test_entry_exists(self, directory):
        config = load(directory)
        if config["type"] == "script-policy":
            entry = REPO_ROOT / config["entry"]
            assert entry.is_file(), f"script {config['entry']} not found"
            assert entry.suffix == ".sh" and entry.parent == REPO_ROOT / "scripts" / "experiments"
        else:
            assert (directory / config["entry"]).is_file()
            assert (directory / "lakefile.lean").is_file()

    def test_submodule_is_declared_and_matches_the_script(self, directory):
        config = load(directory)
        path = project_field(config, "project_submodule")
        if path is None:
            return
        path = path.rstrip("/")
        declared = submodules()
        assert path in declared, f"{path} is not in .gitmodules"
        repo = project_field(config, "project_repo")
        assert repo is None or repo.removesuffix(".git") == declared[path]
        script = (REPO_ROOT / config["entry"]).read_text()
        assert f'PROJECT_DIR="{path}"' in script, f"{config['entry']} does not use {path}"


def test_every_submodule_belongs_to_an_experiment():
    claimed = {project_field(load(d), "project_submodule") for d in DIRECTORIES}
    claimed = {path.rstrip("/") for path in claimed if path}
    assert set(submodules()) == claimed


def test_every_experiment_script_is_used_by_an_experiment():
    used = {load(directory)["entry"] for directory in DIRECTORIES}
    present = {f"scripts/experiments/{path.name}" for path in (REPO_ROOT / "scripts" / "experiments").glob("*.sh")}
    assert present == {entry for entry in used if entry.endswith(".sh")}


def test_the_schema_template_is_valid_toml_with_every_required_field():
    with open(EXPERIMENTS / "experiment.schema.toml", "rb") as f:
        schema = tomllib.load(f)
    assert [key for key in REQUIRED if key not in schema] == []
    assert schema["type"] in TYPES and schema["status"] in STATUSES
