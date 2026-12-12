import os

import pytest

from xlade.core import atomic


def test_write_creates_and_replaces(tmp_path):
    target = tmp_path / "state.json"
    atomic.write_text(str(target), "one")
    atomic.write_text(str(target), "two")
    assert target.read_text() == "two"


def test_success_leaves_no_temporary_files(tmp_path):
    atomic.write_text(str(tmp_path / "state.json"), "data")
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_failed_replace_keeps_the_old_file_and_cleans_up(tmp_path, monkeypatch):
    target = tmp_path / "state.json"
    target.write_text("precious")

    def broken_replace(src, dst):
        raise OSError("disk on fire")

    monkeypatch.setattr(os, "replace", broken_replace)

    with pytest.raises(OSError, match="disk on fire"):
        atomic.write_text(str(target), "new")

    assert target.read_text() == "precious"
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_failure_while_writing_never_touches_the_target(tmp_path, monkeypatch):
    target = tmp_path / "state.json"
    target.write_text("precious")

    def broken_fsync(fd):
        raise OSError("no space left on device")

    monkeypatch.setattr(os, "fsync", broken_fsync)

    with pytest.raises(OSError):
        atomic.write_text(str(target), "new" * 1000)

    assert target.read_text() == "precious"
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]
