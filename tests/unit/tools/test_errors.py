"""tools.errors: turning Lean diagnostics into explanations, against a small private rule database."""

import sqlite3
from contextlib import closing

import pytest

from tools import errors

SCHEMA = """
CREATE TABLE IF NOT EXISTS error_rules (phrase TEXT PRIMARY KEY, explanation TEXT NOT NULL);
INSERT OR IGNORE INTO error_rules VALUES
  ('type mismatch', 'Check the expected and actual types.'),
  ('application type mismatch', 'Check the function argument type.'),
  ('unknown identifier', 'Check the name and its imports.'),
  ('Unsolved Goals', 'Add a tactic for each goal.');
"""


@pytest.fixture
def rules(tmp_path, monkeypatch):
    """Point tools.errors at a private schema and database, the latter not created yet."""
    schema = tmp_path / "rules.sql"
    schema.write_text(SCHEMA, encoding="utf-8")
    database = tmp_path / "rules.sqlite3"
    monkeypatch.setattr(errors, "SCHEMA_PATH", schema)
    monkeypatch.setattr(errors, "DATABASE_PATH", database)
    return database


# --- the database -------------------------------------------------------------------


def test_database_is_created_from_the_schema_on_first_use(rules):
    assert not rules.exists()

    with errors.open_database() as database:
        phrases = {row["phrase"] for row in database.execute("SELECT phrase FROM error_rules")}
    database.close()

    assert phrases == {"type mismatch", "application type mismatch", "unknown identifier", "Unsolved Goals"}


def test_an_existing_database_is_not_reinitialised(rules):
    errors.open_database().close()
    with closing(sqlite3.connect(rules)) as database:
        with database:
            database.execute("DELETE FROM error_rules WHERE phrase = 'type mismatch'")
            database.execute("UPDATE error_rules SET explanation = 'edited' WHERE phrase = 'unknown identifier'")

    reopened = errors.open_database()
    rows = dict(reopened.execute("SELECT phrase, explanation FROM error_rules").fetchall())
    reopened.close()

    assert "type mismatch" not in rows
    assert rows["unknown identifier"] == "edited"


def test_rows_can_be_read_by_column_name(rules):
    database = errors.open_database()
    row = database.execute("SELECT phrase, explanation FROM error_rules WHERE phrase = 'unknown identifier'").fetchone()
    database.close()
    assert (row["phrase"], row["explanation"]) == ("unknown identifier", "Check the name and its imports.")


def test_explanations_always_close_their_connection(rules, monkeypatch):
    opened = []
    real_connect = sqlite3.connect

    def tracking_connect(*args, **kwargs):
        connection = real_connect(*args, **kwargs)
        opened.append(connection)
        return connection

    monkeypatch.setattr(errors.sqlite3, "connect", tracking_connect)

    errors.explanations("unknown identifier")

    assert len(opened) == 1
    with pytest.raises(sqlite3.ProgrammingError):
        opened[0].execute("SELECT 1")


# --- explanations ---------------------------------------------------------------------


def test_a_matching_phrase_yields_its_explanation(rules):
    assert errors.explanations("error: unknown identifier 'value'") == ["Check the name and its imports."]


def test_matching_ignores_case_in_both_message_and_rule(rules):
    assert errors.explanations("UNKNOWN IDENTIFIER x") == ["Check the name and its imports."]
    assert errors.explanations("error: unsolved goals\n⊢ True") == ["Add a tactic for each goal."]


def test_no_match_gives_an_empty_list(rules):
    assert errors.explanations("everything is fine") == []
    assert errors.explanations("") == []


def test_a_specific_rule_hides_the_generic_one_it_contains(rules):
    assert errors.explanations("application type mismatch") == ["Check the function argument type."]


def test_the_generic_rule_applies_when_the_specific_one_does_not(rules):
    assert errors.explanations("type mismatch: expected Nat") == ["Check the expected and actual types."]


def test_unrelated_matches_are_all_reported(rules):
    found = errors.explanations("error: unknown identifier 'x'\nerror: type mismatch")
    assert sorted(found) == ["Check the expected and actual types.", "Check the name and its imports."]


def test_a_phrase_repeated_in_the_message_is_explained_once(rules):
    assert len(errors.explanations("unknown identifier a\nunknown identifier b")) == 1


# --- humanize -------------------------------------------------------------------------


def test_humanize_shows_the_error_and_its_hints(rules):
    assert errors.humanize("unknown identifier 'value'") == (
        "  Lean error  unknown identifier 'value'\n  Explanations\n  [hint]      Check the name and its imports."
    )


def test_humanize_lists_every_hint(rules):
    lines = errors.humanize("unknown identifier x; type mismatch").splitlines()
    assert lines[1] == "  Explanations"
    assert sum(line.startswith("  [hint]") for line in lines) == 2


def test_humanize_says_when_nothing_matches(rules):
    assert errors.humanize("something exotic") == (
        "  Lean error  something exotic\n  [info]      No matching human explanation rule found."
    )
