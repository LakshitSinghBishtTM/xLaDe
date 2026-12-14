import json
import re

import pytest

from xlade.core import runs


@pytest.mark.parametrize("run_id", ["20261209-031500", "20261209-031500-2", "20261209-031500-12"])
def test_valid_ids(run_id):
    assert runs.is_valid_id(run_id)


@pytest.mark.parametrize(
    "run_id",
    [
        "",
        "../x",
        "20261209-031500/../x",
        "last",
        "2026-12-09",
        "20261209-031500.json",
        "20261209-031500\n",
        "20261209-031500-2\n",
        " 20261209-031500",
    ],
)
def test_invalid_ids(run_id):
    assert not runs.is_valid_id(run_id)


def test_save_and_load_round_trip(tmp_project):
    record = {"run_id": "20261209-031500", "experiment_id": "exp-x", "status": "success"}
    runs.save(record)

    loaded = runs.load("20261209-031500")
    assert loaded["experiment_id"] == "exp-x"
    assert loaded["schema"] == runs.SCHEMA


def test_save_leaves_no_temporary_file(tmp_project):
    runs.save({"run_id": "20261209-031500"})
    assert [p.name for p in (tmp_project / ".xlade" / "runs").iterdir()] == ["20261209-031500.json"]


def test_load_missing_run_returns_none(tmp_project):
    assert runs.load("20261209-031500") is None


def test_load_refuses_path_traversal(tmp_project):
    with pytest.raises(ValueError):
        runs.load("../../etc/passwd")


def test_load_corrupt_record_raises(tmp_project):
    (tmp_project / ".xlade" / "runs").mkdir(parents=True)
    (tmp_project / ".xlade" / "runs" / "20261209-031500.json").write_text("{not json")
    with pytest.raises(ValueError, match="cannot read run record"):
        runs.load("20261209-031500")


def test_load_rejects_non_object_record(tmp_project):
    (tmp_project / ".xlade" / "runs").mkdir(parents=True)
    (tmp_project / ".xlade" / "runs" / "20261209-031500.json").write_text(json.dumps([1, 2]))
    with pytest.raises(ValueError):
        runs.load("20261209-031500")


def test_new_run_id_does_not_reuse_an_id(tmp_project):
    first = runs.new_run_id()
    runs.save({"run_id": first})
    second = runs.new_run_id()
    assert second != first
    assert runs.is_valid_id(second)


def test_list_ids_orders_numerically_and_skips_strays(tmp_project):
    for run_id in ["20261209-031500-10", "20261209-031500-2", "20261209-031500", "20261208-235959"]:
        runs.save({"run_id": run_id})
    (tmp_project / ".xlade" / "runs" / "notes.json").write_text("{}")

    assert runs.list_ids() == [
        "20261208-235959",
        "20261209-031500",
        "20261209-031500-2",
        "20261209-031500-10",
    ]


def test_list_ids_empty_without_runs_dir(tmp_project):
    assert runs.list_ids() == []


def test_new_run_id_is_a_timestamp(tmp_project):
    assert re.fullmatch(r"\d{8}-\d{6}", runs.new_run_id())


def test_runs_started_in_the_same_second_get_numbered_ids(tmp_project, monkeypatch):
    monkeypatch.setattr(runs.time, "strftime", lambda fmt: "20261209-031500")

    ids = []
    for _ in range(3):
        ids.append(runs.new_run_id())
        runs.save({"run_id": ids[-1]})

    assert ids == ["20261209-031500", "20261209-031500-2", "20261209-031500-3"]
    assert runs.list_ids() == ids


def test_save_adds_the_schema_version_and_keeps_every_field(tmp_project):
    runs.save({"run_id": "20261209-031500", "environment": {"toolchain": "v4.29.0"}, "rebuilt_from": None})

    stored = json.loads((tmp_project / ".xlade" / "runs" / "20261209-031500.json").read_text())

    assert stored == {
        "schema": runs.SCHEMA,
        "run_id": "20261209-031500",
        "environment": {"toolchain": "v4.29.0"},
        "rebuilt_from": None,
    }


def test_save_creates_the_runs_directory(tmp_project):
    assert not (tmp_project / ".xlade").exists()
    runs.save({"run_id": "20261209-031500"})
    assert (tmp_project / ".xlade" / "runs" / "20261209-031500.json").is_file()


def test_load_refuses_an_invalid_id_before_touching_the_disk(tmp_project, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("opened a file for an invalid id")

    monkeypatch.setattr("builtins.open", forbidden)

    with pytest.raises(ValueError, match="not a valid run id"):
        runs.load("../../secrets")
