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
