import json

import pytest

from xlade.core import runs


@pytest.mark.parametrize("run_id", ["20261209-031500", "20261209-031500-2", "20261209-031500-12"])
def test_valid_ids(run_id):
    assert runs.is_valid_id(run_id)


@pytest.mark.parametrize("run_id", ["", "../x", "20261209-031500/../x", "last", "2026-12-09", "20261209-031500.json"])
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
