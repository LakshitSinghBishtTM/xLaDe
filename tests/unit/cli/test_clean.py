from xlade.cli import clean


def test_clean_removes_the_workspace_with_everything_in_it(initialized_project, capsys):
    (initialized_project / ".xlade" / "runs").mkdir()
    (initialized_project / ".xlade" / "runs" / "20261209-031500.json").write_text("{}")
    (initialized_project / ".xlade" / "metrics.json").write_text("[]")

    clean.run()

    assert not (initialized_project / ".xlade").exists()
    assert "[deleted]  .xlade/" in capsys.readouterr().out


def test_clean_removes_the_global_state(tmp_project, isolated_home, capsys):
    (isolated_home / ".xlade").mkdir()
    (isolated_home / ".xlade" / "mode").write_text("experimental\n")

    clean.run()

    assert not (isolated_home / ".xlade").exists()
    assert isolated_home.is_dir()
    assert "[deleted]  ~/.xlade/" in capsys.readouterr().out


def test_clean_with_nothing_to_remove(tmp_project, capsys):
    assert clean.run() is None

    out = capsys.readouterr().out
    assert "[skip]     .xlade/ not found" in out
    assert "[skip]     ~/.xlade/ not found" in out
    assert "Nothing to clean." in out


def test_clean_counts_what_it_removed(initialized_project, isolated_home, capsys):
    (isolated_home / ".xlade").mkdir()
    clean.run()
    assert "2 item(s) removed." in capsys.readouterr().out


def test_clean_reports_a_mix_of_removed_and_missing(initialized_project, capsys):
    clean.run()
    out = capsys.readouterr().out
    assert "[deleted]  .xlade/" in out
    assert "[skip]     ~/.xlade/ not found" in out
    assert "1 item(s) removed." in out


def test_clean_leaves_everything_else_in_the_project(initialized_project):
    (initialized_project / "README.md").write_text("keep\n")
    (initialized_project / "experiments").mkdir()
    (initialized_project / "lean-toolchain").write_text("v4.29.0\n")

    clean.run()

    assert sorted(p.name for p in initialized_project.iterdir()) == ["README.md", "experiments", "lean-toolchain"]


def test_clean_only_touches_the_current_directory(initialized_project, monkeypatch):
    inner = initialized_project / "inner"
    (inner / ".xlade").mkdir(parents=True)
    monkeypatch.chdir(inner)

    clean.run()

    assert not (inner / ".xlade").exists()
    assert (initialized_project / ".xlade" / "experiments.lock").is_file()


def test_clean_local_only_preserves_global_mode(initialized_project, isolated_home, capsys):
    (isolated_home / ".xlade").mkdir()
    (isolated_home / ".xlade" / "mode").write_text("experimental\n")

    clean.run(local_only=True)

    out = capsys.readouterr().out
    assert not (initialized_project / ".xlade").exists()
    assert (isolated_home / ".xlade" / "mode").read_text() == "experimental\n"
    assert "[keep]     ~/.xlade/" in out
    assert "1 item(s) removed." in out
