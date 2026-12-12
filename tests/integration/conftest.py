import pytest


@pytest.fixture
def workspace(initialized_project, set_mode, make_experiment):
    """An initialised workspace in experimental mode with one passing script experiment, exp-x."""
    set_mode("experimental")
    make_experiment("exp-x", name="Workspace Test", entry="ok.sh")
    (initialized_project / "ok.sh").write_text("exit 0\n")
    return initialized_project
