import pytest

from xlade.core import lean


@pytest.fixture
def workspace(initialized_project, set_mode, make_experiment):
    """An initialised workspace in experimental mode with one passing script experiment, exp-x."""
    set_mode("experimental")
    make_experiment("exp-x", name="Workspace Test", entry="ok.sh")
    (initialized_project / "ok.sh").write_text("exit 0\n")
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
