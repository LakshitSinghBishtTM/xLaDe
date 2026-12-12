"""tools/errors/lean-error-hints.py, the standalone script. Lean and the rule database are faked."""

import importlib.util
import sqlite3
from contextlib import closing

import pytest

from tests.helpers import REPO_ROOT

TOOL_PATH = REPO_ROOT / "tools" / "errors" / "lean-error-hints.py"


@pytest.fixture(scope="module")
def tool():
    # The file name has hyphens, so it cannot be imported normally.
    spec = importlib.util.spec_from_file_location("lean_error_hints", TOOL_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def rules(tool, tmp_path, monkeypatch):
    schema = tmp_path / "error_rules.sql"
    schema.write_text(
        """
        CREATE TABLE error_rules (phrase TEXT PRIMARY KEY, explanation TEXT NOT NULL);
        INSERT INTO error_rules VALUES
          ('type mismatch', 'Check the expected and actual types.'),
          ('application type mismatch', 'Check the function argument type.'),
          ('unknown identifier', 'Check the name and its imports.');
        """,
        encoding="utf-8",
    )
    monkeypatch.setattr(tool, "DATABASE_PATH", tmp_path / "error_rules.sqlite3")
    monkeypatch.setattr(tool, "SCHEMA_PATH", schema)


def run_main(tool, monkeypatch, capsys, lean_result, *argv):
    """Run main() with run_lean replaced; returns (exit code, printed text)."""
    monkeypatch.setattr(tool, "run_lean", lambda path: lean_result)
    monkeypatch.setattr(tool.sys, "argv", ["lean-error-hints.py", *argv])
    code = tool.main()
    return code, capsys.readouterr().out


# --- explanations -----------------------------------------------------------------------


def test_explanations_come_from_the_database(tool, rules):
    assert tool.explanations("unknown identifier: value") == ["Check the name and its imports."]


def test_a_specific_rule_hides_the_generic_one(tool, rules):
    assert tool.explanations("application type mismatch") == ["Check the function argument type."]


def test_matching_ignores_case_and_unmatched_text_gives_nothing(tool, rules):
    assert tool.explanations("TYPE MISMATCH") == ["Check the expected and actual types."]
    assert tool.explanations("all good") == []


def test_database_is_built_from_the_schema_when_missing(tool, rules):
    assert not tool.DATABASE_PATH.exists()
    tool.explanations("type mismatch")
    with closing(sqlite3.connect(tool.DATABASE_PATH)) as database:
        assert database.execute("SELECT COUNT(*) FROM error_rules").fetchone() == (3,)


# --- running lean -----------------------------------------------------------------------


def test_run_lean_reports_127_when_lean_is_missing(tool, monkeypatch):
    monkeypatch.setattr(tool.shutil, "which", lambda name: None)
    assert tool.run_lean("Example.lean") == (127, "")


def test_run_lean_keeps_output_from_both_streams(tool, monkeypatch):
    monkeypatch.setattr(tool.shutil, "which", lambda name: "/usr/bin/lean")
    monkeypatch.setattr(
        tool.subprocess,
        "run",
        lambda command, **kw: tool.subprocess.CompletedProcess(command, 1, stdout="out\n", stderr="err\n"),
    )
    assert tool.run_lean("Example.lean") == (1, "out\nerr\n")


def test_run_lean_that_cannot_start_is_127_with_the_reason(tool, monkeypatch):
    monkeypatch.setattr(tool.shutil, "which", lambda name: "/usr/bin/lean")

    def cannot_start(command, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(tool.subprocess, "run", cannot_start)

    code, text = tool.run_lean("Example.lean")
    assert code == 127 and "denied" in text


# --- main -------------------------------------------------------------------------------


@pytest.mark.parametrize("argv", [[], ["a.lean", "b.lean"]])
def test_main_needs_exactly_one_file(tool, monkeypatch, capsys, argv):
    code, out = run_main(tool, monkeypatch, capsys, (0, ""), *argv)
    assert code == 1
    assert "Usage: lean-error-hints.py <lean-file>" in out


def test_main_reports_lean_missing(tool, monkeypatch, capsys):
    code, out = run_main(tool, monkeypatch, capsys, (127, ""), "Example.lean")

    assert code == 127
    assert "xLaDe Lean Error Humanizer" in out
    assert "File        Example.lean" in out
    assert "[error]  Lean was not found on PATH." in out
    assert "Status:" not in out


def test_main_success_without_diagnostics(tool, monkeypatch, capsys):
    code, out = run_main(tool, monkeypatch, capsys, (0, ""), "Example.lean")

    assert code == 0
    assert "[ok]     Lean completed without diagnostics." in out
    assert "Status: success" in out


def test_main_failure_without_diagnostic_text(tool, monkeypatch, capsys):
    code, out = run_main(tool, monkeypatch, capsys, (1, ""), "Example.lean")

    assert code == 1
    assert "[error]  Lean returned an error without diagnostic text." in out
    assert "Status: failed" in out


def test_main_shows_diagnostics_then_hints(tool, rules, monkeypatch, capsys):
    code, out = run_main(tool, monkeypatch, capsys, (1, "error: unknown identifier 'value'\n"), "Example.lean")

    assert code == 1
    assert out.index("unknown identifier 'value'") < out.index("Human explanations")
    assert "[hint]   Check the name and its imports." in out
    assert "Status: failed" in out


def test_main_says_when_no_rule_matches(tool, rules, monkeypatch, capsys):
    _, out = run_main(tool, monkeypatch, capsys, (1, "error: something exotic\n"), "Example.lean")
    assert "[info]   No matching human explanation rule found." in out


def test_warnings_alone_still_get_explained_and_succeed(tool, rules, monkeypatch, capsys):
    code, out = run_main(tool, monkeypatch, capsys, (0, "warning: type mismatch in comment\n"), "Example.lean")
    assert code == 0
    assert "[hint]" in out and "Status: success" in out
