"""Run the elan wrappers against the real elan binary. Skipped where elan is not installed."""

import shutil

import pytest

from xlade.core import environment, lean

pytestmark = pytest.mark.skipif(shutil.which("elan") is None, reason="elan is not installed")


@pytest.fixture
def elan_home(monkeypatch, tmp_path):
    """A private ELAN_HOME holding toolchain directories, laid out the way elan stores them."""
    home = tmp_path / "elan"
    for name in ["leanprover--lean4---v4.29.0-rc8", "leanprover--lean4---v4.32.2", "leanprover--lean4---stable"]:
        (home / "toolchains" / name / "bin").mkdir(parents=True)
        (home / "toolchains" / name / "bin" / "lean").write_text("#!/bin/sh\n")
    monkeypatch.setenv("ELAN_HOME", str(home))
    return home


def test_listing_parses_what_real_elan_prints(elan_home):
    result = lean.elan_toolchain_list()
    assert result
    assert environment.parse_toolchain_list(result.stdout) == [
        "leanprover/lean4:stable",
        "leanprover/lean4:v4.29.0-rc8",
        "leanprover/lean4:v4.32.2",
    ]


def test_ensure_toolchain_sees_an_installed_toolchain(elan_home):
    assert environment.ensure_toolchain("leanprover/lean4:v4.29.0-rc8") == "present"


def test_empty_elan_home_lists_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("ELAN_HOME", str(tmp_path / "empty"))
    result = lean.elan_toolchain_list()
    assert environment.parse_toolchain_list(result.stdout) == []
