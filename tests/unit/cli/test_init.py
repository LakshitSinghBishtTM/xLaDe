import os

from xlade.cli import init
from xlade.core import workspace


def test_init_creates_the_workspace_files(tmp_project):
    init.run()

    state = tmp_project / ".xlade"
    assert sorted(os.listdir(state)) == ["experiments.lock", "last-run"]
    assert (state / "last-run").read_text() == "none\n"
    assert (state / "experiments.lock").read_text().startswith("#")


def test_init_reports_what_it_created(tmp_project, capsys):
    init.run()
    out = capsys.readouterr().out
    assert "Workspace initialised." in out
    assert "Created  .xlade/experiments.lock" in out
    assert "xlade mode experimental" in out


def test_init_twice_warns_and_changes_nothing(tmp_project, capsys):
    init.run()
    (tmp_project / ".xlade" / "last-run").write_text("exp-001\n")
    (tmp_project / ".xlade" / "metrics.json").write_text("[]\n")
    capsys.readouterr()

    init.run()

    assert "already initialised" in capsys.readouterr().out
    assert (tmp_project / ".xlade" / "last-run").read_text() == "exp-001\n"
    assert (tmp_project / ".xlade" / "metrics.json").read_text() == "[]\n"


def test_init_refuses_when_only_the_state_directory_exists(tmp_project, capsys):
    (tmp_project / ".xlade").mkdir()
    init.run()
    assert "already initialised" in capsys.readouterr().out
    assert os.listdir(tmp_project / ".xlade") == []


def test_init_acts_on_the_current_directory_even_inside_a_workspace(tmp_project, monkeypatch):
    init.run()
    inner = tmp_project / "inner"
    inner.mkdir()
    monkeypatch.chdir(inner)

    init.run()

    assert (inner / ".xlade" / "experiments.lock").is_file()


def test_a_fresh_workspace_is_found_from_its_subdirectories(tmp_project):
    # init and workspace must agree on which file marks an initialised workspace.
    init.run()
    deep = tmp_project / "experiments" / "exp-x"
    deep.mkdir(parents=True)

    assert (tmp_project / ".xlade" / workspace.MARKER).is_file()
    assert workspace.find_root(str(deep)) == str(tmp_project)
