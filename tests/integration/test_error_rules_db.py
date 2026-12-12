"""The rule database that ships with xLaDe, as opposed to the small ones the unit tests build."""

import importlib.util
import sqlite3

import pytest

from tests.helpers import REPO_ROOT
from tools import errors

ERRORS_DIR = REPO_ROOT / "tools" / "errors"


def rows(database):
    return set(database.execute("SELECT phrase, explanation FROM error_rules"))


@pytest.fixture(scope="module")
def shipped():
    database = sqlite3.connect(f"file:{errors.DATABASE_PATH}?mode=ro", uri=True)
    yield database
    database.close()


@pytest.fixture(scope="module")
def from_schema():
    database = sqlite3.connect(":memory:")
    database.executescript((ERRORS_DIR / "error_rules.sql").read_text(encoding="utf-8"))
    yield database
    database.close()


def test_shipped_database_matches_the_sql_it_is_built_from(shipped, from_schema):
    assert rows(shipped) == rows(from_schema)


def test_schema_can_be_applied_twice(from_schema):
    before = rows(from_schema)
    from_schema.executescript((ERRORS_DIR / "error_rules.sql").read_text(encoding="utf-8"))
    assert rows(from_schema) == before


def test_every_rule_has_a_phrase_and_a_one_line_sentence(shipped):
    for phrase, explanation in rows(shipped):
        assert phrase.strip() == phrase and phrase, repr(phrase)
        assert "\n" not in explanation and explanation.endswith("."), repr(explanation)


def test_no_two_phrases_differ_only_by_case(shipped):
    phrases = [phrase.lower() for phrase, _ in rows(shipped)]
    assert len(phrases) == len(set(phrases))


@pytest.mark.parametrize(
    ("diagnostic", "expected"),
    [
        ("error: unknown identifier 'foo'", "Lean cannot find this name"),
        ("error: type mismatch\n  expected Nat", "different type from the type Lean expected"),
        ("error: application type mismatch", "does not have the type required by this function"),
        ("error: unsolved goals\n⊢ 1 = 1", "proof goals left"),
        ("error: failed to synthesize instance Add Foo", "typeclass instance"),
        ("warning: declaration uses 'sorry'", "unfinished proof"),
        ("error: unexpected token ')'; expected term", "syntax it did not expect"),
    ],
)
def test_common_lean_errors_are_explained(diagnostic, expected):
    (found,) = errors.explanations(diagnostic)
    assert expected in found


def test_a_specific_shipped_rule_wins_over_its_generic_one():
    assert errors.explanations("application type mismatch") != errors.explanations("type mismatch")
    assert len(errors.explanations("application type mismatch")) == 1


def test_the_package_and_the_standalone_script_explain_errors_identically(shipped):
    spec = importlib.util.spec_from_file_location("lean_error_hints", ERRORS_DIR / "lean-error-hints.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)

    samples = [phrase for phrase, _ in rows(shipped)] + ["application type mismatch", "no rule here"]
    for sample in samples:
        assert script.explanations(sample) == errors.explanations(sample), sample


def test_humanize_formats_a_real_error():
    out = errors.humanize("unknown identifier 'value'")
    assert out.startswith("  Lean error  unknown identifier 'value'")
    assert "[hint]      Lean cannot find this name." in out
