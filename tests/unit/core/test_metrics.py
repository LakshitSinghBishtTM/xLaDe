import json

import pytest

from xlade.core import atomic, metrics


@pytest.fixture
def state(initialized_project):
    return initialized_project / ".xlade"


def _entry(n=1):
    return {"experiment_id": f"exp-{n}", "status": "success"}


def _corrupt_copies(state):
    return sorted(p for p in state.iterdir() if ".corrupt-" in p.name)


def test_append_creates_the_history(state):
    assert metrics.append(_entry()) is True
    assert json.loads((state / "metrics.json").read_text()) == [_entry()]


def test_append_keeps_existing_entries(state):
    metrics.append(_entry(1))
    metrics.append(_entry(2))
    assert [e["experiment_id"] for e in json.loads((state / "metrics.json").read_text())] == ["exp-1", "exp-2"]


def test_invalid_json_is_set_aside_not_deleted(state, capsys):
    (state / "metrics.json").write_text("not valid json{{")

    assert metrics.append(_entry()) is True

    (saved,) = _corrupt_copies(state)
    assert saved.read_text() == "not valid json{{"
    assert json.loads((state / "metrics.json").read_text()) == [_entry()]
    out = capsys.readouterr().out
    assert "[warn]" in out
    assert saved.name in out


@pytest.mark.parametrize("content", ['{"runs": []}', '"text"', "[1, 2, 3]", '[{"ok": 1}, "stray"]'])
def test_valid_json_that_is_not_a_run_list_is_set_aside(state, content):
    (state / "metrics.json").write_text(content)

    assert metrics.append(_entry()) is True

    (saved,) = _corrupt_copies(state)
    assert saved.read_text() == content
    assert json.loads((state / "metrics.json").read_text()) == [_entry()]


def test_repeated_corruption_never_overwrites_an_earlier_backup(state):
    (state / "metrics.json").write_text("first{")
    metrics.append(_entry())
    (state / "metrics.json").write_text("second{")
    metrics.append(_entry())

    assert sorted(p.read_text() for p in _corrupt_copies(state)) == ["first{", "second{"]


def test_unreadable_history_is_left_untouched(state, monkeypatch, capsys):
    metrics.append(_entry(1))
    before = (state / "metrics.json").read_text()
    real_open = open

    def deny_reads(path, mode="r", *args, **kwargs):
        if str(path) == metrics.METRICS_PATH and "r" in mode:
            raise PermissionError(13, "Permission denied", str(path))
        return real_open(path, mode, *args, **kwargs)

    monkeypatch.setattr("builtins.open", deny_reads)

    assert metrics.append(_entry(2)) is False

    monkeypatch.undo()
    assert (state / "metrics.json").read_text() == before
    assert _corrupt_copies(state) == []
    assert "left untouched" in capsys.readouterr().out


def test_failed_write_keeps_the_old_history(state, monkeypatch, capsys):
    metrics.append(_entry(1))

    def broken(path, text):
        raise OSError("disk full")

    monkeypatch.setattr(atomic, "write_text", broken)

    assert metrics.append(_entry(2)) is False

    assert json.loads((state / "metrics.json").read_text()) == [_entry(1)]
    assert "disk full" in capsys.readouterr().out


def test_history_is_pretty_printed_json_ending_in_a_newline(state):
    metrics.append(_entry())
    text = (state / "metrics.json").read_text()
    assert text.endswith("]\n")
    assert text == json.dumps([_entry()], indent=2) + "\n"


def test_an_empty_history_file_is_set_aside(state):
    # An empty file is what a crash during an old non-atomic write used to leave behind.
    (state / "metrics.json").write_text("")

    assert metrics.append(_entry()) is True

    (saved,) = _corrupt_copies(state)
    assert saved.read_text() == ""


def test_append_outside_a_workspace_warns_and_reports_failure(tmp_project, capsys):
    assert metrics.append(_entry()) is False
    assert "Could not write" in capsys.readouterr().out
    assert not (tmp_project / ".xlade").exists()


def test_history_that_cannot_be_set_aside_is_left_in_place(state, monkeypatch, capsys):
    (state / "metrics.json").write_text("garbage{")

    def cannot_move(src, dst):
        raise OSError("read-only file system")

    monkeypatch.setattr(metrics.os, "replace", cannot_move)

    assert metrics.append(_entry()) is False

    assert (state / "metrics.json").read_text() == "garbage{"
    out = capsys.readouterr().out
    assert "could not be set aside" in out
    assert "left untouched" in out


def test_a_directory_in_place_of_the_history_is_not_touched(state, capsys):
    (state / "metrics.json").mkdir()

    assert metrics.append(_entry()) is False

    assert (state / "metrics.json").is_dir()
    assert _corrupt_copies(state) == []
    assert "left untouched" in capsys.readouterr().out
