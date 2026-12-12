import os

import pytest

from xlade.core import atomic


@pytest.fixture
def directory(tmp_path):
    """A directory holding only what the test writes, so leftovers are easy to spot."""
    path = tmp_path / "data"
    path.mkdir()
    return path


def names(directory):
    return sorted(p.name for p in directory.iterdir())


def test_write_creates_a_new_file(directory):
    atomic.write_text(str(directory / "state.json"), "one")
    assert (directory / "state.json").read_text() == "one"


def test_write_replaces_an_existing_file(directory):
    target = directory / "state.json"
    atomic.write_text(str(target), "one")
    atomic.write_text(str(target), "two")
    assert target.read_text() == "two"


def test_text_is_written_as_utf8(directory):
    target = directory / "state.json"
    atomic.write_text(str(target), "λ → ∀")
    assert target.read_bytes() == "λ → ∀".encode("utf-8")


def test_success_leaves_no_temporary_files(directory):
    atomic.write_text(str(directory / "state.json"), "data")
    assert names(directory) == ["state.json"]


def test_data_is_flushed_to_disk_before_the_rename(directory, monkeypatch):
    order = []
    monkeypatch.setattr(os, "fsync", lambda fd: order.append("fsync"))
    real_replace = os.replace
    monkeypatch.setattr(os, "replace", lambda src, dst: (order.append("replace"), real_replace(src, dst)))

    atomic.write_text(str(directory / "state.json"), "data")

    assert order == ["fsync", "replace"]


def test_failed_replace_keeps_the_old_file_and_cleans_up(directory, monkeypatch):
    target = directory / "state.json"
    target.write_text("precious")

    def broken_replace(src, dst):
        raise OSError("disk on fire")

    monkeypatch.setattr(os, "replace", broken_replace)

    with pytest.raises(OSError, match="disk on fire"):
        atomic.write_text(str(target), "new")

    assert target.read_text() == "precious"
    assert names(directory) == ["state.json"]


def test_failure_while_writing_never_touches_the_target(directory, monkeypatch):
    target = directory / "state.json"
    target.write_text("precious")

    def broken_fsync(fd):
        raise OSError("no space left on device")

    monkeypatch.setattr(os, "fsync", broken_fsync)

    with pytest.raises(OSError, match="no space left"):
        atomic.write_text(str(target), "new" * 1000)

    assert target.read_text() == "precious"
    assert names(directory) == ["state.json"]


def test_failure_creating_a_new_file_leaves_nothing_behind(directory, monkeypatch):
    monkeypatch.setattr(os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("boom")))

    with pytest.raises(OSError):
        atomic.write_text(str(directory / "state.json"), "data")

    assert names(directory) == []


def test_interruption_also_cleans_up(directory, monkeypatch):
    # Ctrl+C is a BaseException, not an Exception; the temporary file must still go.
    def interrupted(fd):
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "fsync", interrupted)

    with pytest.raises(KeyboardInterrupt):
        atomic.write_text(str(directory / "state.json"), "data")

    assert names(directory) == []


def test_failed_cleanup_does_not_hide_the_original_error(directory, monkeypatch):
    def broken_replace(src, dst):
        raise OSError("original failure")

    def broken_unlink(path):
        raise OSError("cleanup failure")

    monkeypatch.setattr(os, "replace", broken_replace)
    monkeypatch.setattr(os, "unlink", broken_unlink)

    with pytest.raises(OSError, match="original failure"):
        atomic.write_text(str(directory / "state.json"), "data")


def test_missing_parent_directory_is_an_error(directory):
    with pytest.raises(OSError):
        atomic.write_text(str(directory / "missing" / "state.json"), "data")
