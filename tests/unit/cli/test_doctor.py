import json
import os

import pytest

from xlade.cli import doctor
from xlade.cli.exitcodes import ExitCode


@pytest.fixture
def tools(monkeypatch):
    """Choose which of elan and lake are 'installed'."""

    def choose(*available):
        monkeypatch.setattr(doctor.shutil, "which", lambda name: f"/usr/bin/{name}" if name in available else None)

    choose("elan", "lake")
    return choose


@pytest.fixture
def healthy(tmp_project, tools):
    """Everything doctor checks is in place: tools, lean-toolchain, an initialised workspace."""
    (tmp_project / "lean-toolchain").write_text("leanprover/lean4:v4.29.0\n")
    (tmp_project / ".xlade").mkdir()
    return tmp_project


def check(capsys):
    code = doctor.run()
    return code, capsys.readouterr().out


def write_history(project, entries):
    (project / ".xlade" / "metrics.json").write_text(json.dumps(entries))


# --- dependencies -----------------------------------------------------------------


def test_a_healthy_project_passes(healthy, capsys):
    code, out = check(capsys)

    assert code == ExitCode.OK
    assert "All checks passed." in out
    assert "[error]" not in out


def test_missing_elan_is_reported_with_the_install_command(healthy, tools, capsys):
    tools("lake")

    code, out = check(capsys)

    assert code == ExitCode.ENVIRONMENT
    assert "elan" in out and "not found" in out
    assert "curl https://elan.lean-lang.org/elan-init.sh -sSf | sh" in out
    assert "1 issue found." in out


def test_missing_lake_is_reported_with_the_toolchain_command(healthy, tools, capsys):
    tools("elan")

    code, out = check(capsys)

    assert code == ExitCode.ENVIRONMENT
    assert "elan toolchain install leanprover/lean4:stable" in out
    assert "1 issue found." in out


def test_missing_lean_toolchain_file_is_reported_with_a_fix(healthy, capsys):
    (healthy / "lean-toolchain").unlink()

    code, out = check(capsys)

    assert code == ExitCode.ENVIRONMENT
    assert "echo 'leanprover/lean4:stable' > lean-toolchain" in out


def test_present_lean_toolchain_shows_its_contents(healthy, capsys):
    _, out = check(capsys)
    assert "present  (leanprover/lean4:v4.29.0)" in out


def test_every_missing_dependency_counts_as_an_issue(tmp_project, tools, capsys):
    tools()

    code, out = check(capsys)

    assert code == ExitCode.ENVIRONMENT
    assert "3 issues found." in out


# --- workspace ----------------------------------------------------------------------


def test_uninitialised_workspace_is_a_warning_not_an_issue(healthy, capsys):
    os.rmdir(healthy / ".xlade")

    code, out = check(capsys)

    assert code == ExitCode.OK
    assert "not initialised" in out and "[warn]" in out
    assert "Run: xlade init" in out
    assert "All checks passed." in out


def test_initialised_workspace_is_ok(healthy, capsys):
    _, out = check(capsys)
    assert "[ok]" in out and "initialised" in out and "not initialised" not in out


def test_mode_is_shown_from_the_global_file(healthy, set_mode, capsys):
    set_mode("stable")
    _, out = check(capsys)
    assert "mode" in out and "stable" in out


@pytest.mark.parametrize("initialised", [True, False])
def test_mode_not_set_is_shown_either_way(healthy, initialised, capsys):
    if not initialised:
        os.rmdir(healthy / ".xlade")
    _, out = check(capsys)
    assert "not set" in out


def test_empty_mode_file_counts_as_not_set(healthy, set_mode, isolated_home, capsys):
    set_mode("")
    _, out = check(capsys)
    assert "not set" in out


def test_last_run_is_shown(healthy, capsys):
    (healthy / ".xlade" / "last-run").write_text("exp-003-doc-coverage\n")
    _, out = check(capsys)
    assert "exp-003-doc-coverage" in out


def test_last_run_defaults_to_none(healthy, capsys):
    _, out = check(capsys)
    assert "last run" in out and "none" in out


# --- run history --------------------------------------------------------------------


def test_no_history_yet(healthy, capsys):
    _, out = check(capsys)
    assert "none recorded yet" in out
    assert "Recent runs" not in out


def test_empty_history_counts_as_none(healthy, capsys):
    write_history(healthy, [])
    _, out = check(capsys)
    assert "none recorded yet" in out


def test_history_is_summarised_by_status(healthy, capsys):
    write_history(
        healthy,
        [
            {"experiment_id": "exp-a", "mode": "experimental", "timestamp": "2026-12-01 10:00:00", "status": "success"},
            {"experiment_id": "exp-b", "mode": "experimental", "timestamp": "2026-12-01 11:00:00", "status": "failed"},
            {"experiment_id": "exp-c", "mode": "experimental", "timestamp": "2026-12-01 12:00:00", "status": "success"},
        ],
    )

    code, out = check(capsys)

    assert code == ExitCode.OK
    assert "3  (success: 2, failed: 1)" in out
    assert "Recent runs:" in out
    assert "exp-b" in out and "2026-12-01 11:00:00" in out


def test_only_the_five_most_recent_runs_are_listed(healthy, capsys):
    write_history(healthy, [{"experiment_id": f"exp-{n}", "status": "success"} for n in range(7)])

    _, out = check(capsys)

    assert "7  (success: 7)" in out
    assert "exp-0" not in out and "exp-1" not in out
    assert all(f"exp-{n}" in out for n in range(2, 7))


def test_runs_with_missing_fields_do_not_crash_the_report(healthy, capsys):
    write_history(healthy, [{}, {"status": "failed"}])

    code, out = check(capsys)

    assert code == ExitCode.OK
    assert "unknown: 1, failed: 1" in out


@pytest.mark.parametrize("content", ["not json{", '{"runs": []}', "[1, 2]", '[{"ok": 1}, "stray"]', ""])
def test_a_history_that_is_not_a_run_list_is_an_issue(healthy, content, capsys):
    (healthy / ".xlade" / "metrics.json").write_text(content)

    code, out = check(capsys)

    assert code == ExitCode.ENVIRONMENT
    assert "metrics.json is corrupted" in out
    assert "metrics.json.corrupt-" in out
    assert "1 issue found." in out


def test_a_history_that_cannot_be_read_is_an_issue(healthy, monkeypatch, capsys):
    (healthy / ".xlade" / "metrics.json").write_text("[]")
    real_open = open

    def deny(path, *args, **kwargs):
        if str(path).endswith("metrics.json"):
            raise PermissionError(13, "Permission denied", str(path))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", deny)

    code, out = check(capsys)

    assert code == ExitCode.ENVIRONMENT
    assert "metrics.json is corrupted" in out


def test_issues_from_dependencies_and_history_add_up(healthy, tools, capsys):
    tools()
    (healthy / ".xlade" / "metrics.json").write_text("{")

    _, out = check(capsys)

    assert "3 issues found." in out


# --- doctor only looks ---------------------------------------------------------------


def snapshot(root):
    return {
        str(path.relative_to(root)): path.read_bytes() if path.is_file() else None for path in sorted(root.rglob("*"))
    }


def test_doctor_never_changes_anything(healthy, capsys):
    write_history(healthy, [{"status": "success"}])
    (healthy / ".xlade" / "metrics.json.bak").write_text("x")
    before = snapshot(healthy)

    doctor.run()

    assert snapshot(healthy) == before


def test_doctor_closes_every_file_it_opens(healthy, capsys, monkeypatch):
    write_history(healthy, [{"status": "success"}])
    opened = []
    real_open = open

    def tracking_open(*args, **kwargs):
        handle = real_open(*args, **kwargs)
        opened.append(handle)
        return handle

    monkeypatch.setattr("builtins.open", tracking_open)

    doctor.run()

    assert opened
    assert all(handle.closed for handle in opened)


def test_doctor_leaves_a_corrupt_history_for_the_next_run_to_handle(healthy):
    (healthy / ".xlade" / "metrics.json").write_text("{")
    doctor.run()
    assert (healthy / ".xlade" / "metrics.json").read_text() == "{"
    assert [p.name for p in (healthy / ".xlade").iterdir()] == ["metrics.json"]


def test_doctor_json_reports_dependencies_verifiers_and_workspace_state(healthy, tools, set_mode, capsys):
    tools("elan", "lake", "leanchecker", "nanoda_bin")
    set_mode("experimental")
    write_history(healthy, [{"experiment_id": "exp-a", "status": "success"}])

    code = doctor.run(as_json=True)
    payload = json.loads(capsys.readouterr().out)

    assert code == ExitCode.OK
    assert payload["healthy"] is True
    assert payload["issues"] == 0
    assert payload["dependencies"]["elan"] is True
    assert payload["dependencies"]["lake"] is True
    assert payload["dependencies"]["lean_toolchain"] == "leanprover/lean4:v4.29.0"
    assert "leanchecker" in payload["dependencies"]["verifiers"]
    assert "nanoda_bin" in payload["dependencies"]["verifiers"]
    assert payload["state"]["workspace_initialised"] is True
    assert payload["state"]["mode"] == "experimental"
    assert payload["state"]["recorded_runs"] == 1
