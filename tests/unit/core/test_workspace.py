import os

from xlade.core import workspace


def _init(path):
    (path / ".xlade").mkdir(parents=True)
    (path / ".xlade" / "experiments.lock").write_text("# Locked experiments\n")


def test_current_directory_with_state_is_the_root(tmp_path):
    _init(tmp_path)
    assert workspace.find_root(str(tmp_path)) == str(tmp_path)


def test_finds_the_root_from_a_subdirectory(tmp_path):
    _init(tmp_path)
    deep = tmp_path / "experiments" / "exp-x" / "proj"
    deep.mkdir(parents=True)
    assert workspace.find_root(str(deep)) == str(tmp_path)


def test_no_workspace_anywhere_returns_none(tmp_path):
    (tmp_path / "a" / "b").mkdir(parents=True)
    assert workspace.find_root(str(tmp_path / "a" / "b")) is None


def test_nearest_workspace_wins(tmp_path):
    _init(tmp_path)
    inner = tmp_path / "inner"
    _init(inner)
    (inner / "sub").mkdir()
    assert workspace.find_root(str(inner / "sub")) == str(inner)


def test_global_state_directory_is_not_mistaken_for_a_workspace(tmp_path):
    # ~/.xlade holds only `mode`; a project somewhere under home must not adopt it.
    (tmp_path / ".xlade").mkdir()
    (tmp_path / ".xlade" / "mode").write_text("experimental\n")
    project = tmp_path / "projects" / "demo"
    project.mkdir(parents=True)
    assert workspace.find_root(str(project)) is None


def test_enter_moves_into_the_root_and_says_so(tmp_path, monkeypatch, capsys):
    _init(tmp_path)
    sub = tmp_path / "a" / "b"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)

    assert workspace.enter() == str(tmp_path)

    assert os.getcwd() == str(tmp_path)
    assert f"Using workspace: {tmp_path}" in capsys.readouterr().out


def test_enter_is_silent_when_already_at_the_root(tmp_path, monkeypatch, capsys):
    _init(tmp_path)
    monkeypatch.chdir(tmp_path)

    assert workspace.enter() == str(tmp_path)
    assert capsys.readouterr().out == ""


def test_enter_does_nothing_without_a_workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert workspace.enter() is None
    assert os.getcwd() == str(tmp_path)


def test_find_root_defaults_to_the_current_directory(tmp_path, monkeypatch):
    _init(tmp_path)
    sub = tmp_path / "sub"
    sub.mkdir()
    monkeypatch.chdir(sub)

    assert workspace.find_root() == str(tmp_path)


def test_a_state_directory_without_the_marker_counts_in_the_current_directory_only(tmp_path):
    # `xlade init` has not run, but .xlade exists here (mode was set, or a run created it).
    (tmp_path / ".xlade").mkdir()
    (tmp_path / "sub").mkdir()

    assert workspace.find_root(str(tmp_path)) == str(tmp_path)
    assert workspace.find_root(str(tmp_path / "sub")) is None


def test_a_state_file_is_not_a_state_directory(tmp_path):
    (tmp_path / ".xlade").write_text("not a directory")
    assert workspace.find_root(str(tmp_path)) is None


def test_enter_gives_up_quietly_when_the_root_cannot_be_entered(tmp_path, monkeypatch, capsys):
    _init(tmp_path)
    sub = tmp_path / "sub"
    sub.mkdir()
    monkeypatch.chdir(sub)

    def denied(path):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(workspace.os, "chdir", denied)

    assert workspace.enter() is None
    assert os.getcwd() == str(sub)
    assert capsys.readouterr().out == ""
