"""tools.files_extraction.cat: displaying and inspecting Lean files. Lean itself is always faked."""

import argparse

import pytest

from tools.files_extraction import cat

SAMPLE = (
    "import Mathlib\n"
    "import Std.Data\n"
    "\n"
    "namespace Demo\n"
    "theorem foo : True := by trivial\n"
    "\n"
    "\n"
    "def bar (n : Nat) := n\n"
    "end Demo\n"
)


def lean_file(directory, content=SAMPLE, name="Example.lean"):
    path = directory / name
    path.write_text(content, encoding="utf-8")
    return path


def options(**overrides):
    """An argparse namespace with every option at its default, for calling the helpers directly."""
    parsed = cat.build_parser().parse_args([])
    for key, value in overrides.items():
        setattr(parsed, key, value)
    return parsed


@pytest.fixture
def lean_says(monkeypatch):
    """Make `lean` report (exit code, diagnostics). Returns the list of files it was asked to check."""
    checked = []

    def configure(code=0, text=""):
        monkeypatch.setattr(cat, "run_lean", lambda path: checked.append(path) or (code, text))
        return checked

    return configure


def output(capsys):
    return capsys.readouterr().out


# --- line ranges ----------------------------------------------------------------------


@pytest.mark.parametrize(("text", "expected"), [("2-5", (2, 5)), ("3-3", (3, 3)), ("1-100", (1, 100))])
def test_line_range_is_parsed(text, expected):
    assert cat.parse_line_range(text) == expected


@pytest.mark.parametrize("text", ["", "5", "a-b", "abc", "0-3", "5-3", "-3", "3-", "1-2-3"])
def test_bad_line_ranges_are_rejected(text):
    with pytest.raises(argparse.ArgumentTypeError):
        cat.parse_line_range(text)


# --- choosing and rendering lines ---------------------------------------------------------


@pytest.mark.parametrize(
    ("choice", "expected", "start"),
    [
        ({}, ["a", "b", "c", "d"], 1),
        ({"head": 2}, ["a", "b"], 1),
        ({"head": 0}, [], 1),
        ({"head": 99}, ["a", "b", "c", "d"], 1),
        ({"tail": 2}, ["c", "d"], 3),
        ({"tail": 99}, ["a", "b", "c", "d"], 1),
        ({"lines": (2, 3)}, ["b", "c"], 2),
        ({"lines": (3, 99)}, ["c", "d"], 3),
        ({"head": 1, "tail": 1, "lines": (2, 3)}, ["a"], 1),
        ({"tail": 1, "lines": (2, 3)}, ["d"], 4),
    ],
)
def test_select_lines(choice, expected, start):
    assert cat.select_lines(["a", "b", "c", "d"], options(**choice)) == (expected, start)


def test_plain_rendering_is_the_file_without_a_trailing_newline(tmp_path):
    assert cat.render_file(lean_file(tmp_path, "one\ntwo\n"), options()) == "one\ntwo"


def test_empty_file_renders_as_nothing(tmp_path):
    assert cat.render_file(lean_file(tmp_path, ""), options()) == ""


def test_windows_line_endings_are_not_shown_as_carriage_returns(tmp_path):
    assert cat.render_file(lean_file(tmp_path, "one\r\ntwo\r\n"), options()) == "one\ntwo"


def test_number_all_lines(tmp_path):
    assert cat.render_file(lean_file(tmp_path, "a\n\nb\n"), options(number=True)) == "     1\ta\n     2\t\n     3\tb"


def test_number_nonblank_lines_keeps_line_positions(tmp_path):
    rendered = cat.render_file(lean_file(tmp_path, "a\n\nb\n"), options(number_nonblank=True))
    assert rendered == "     1\ta\n\n     3\tb"


def test_number_all_wins_over_number_nonblank(tmp_path):
    rendered = cat.render_file(lean_file(tmp_path, "a\n\nb\n"), options(number=True, number_nonblank=True))
    assert "     2\t" in rendered


def test_numbers_follow_the_original_line_when_showing_a_slice(tmp_path):
    rendered = cat.render_file(lean_file(tmp_path, "a\nb\nc\nd\n"), options(number=True, lines=(3, 4)))
    assert rendered == "     3\tc\n     4\td"


def test_squeeze_blank_collapses_runs_of_blank_lines(tmp_path):
    rendered = cat.render_file(lean_file(tmp_path, "a\n\n\n\nb\n\nc\n"), options(squeeze_blank=True))
    assert rendered == "a\n\nb\n\nc"


def test_show_ends_and_tabs(tmp_path):
    path = lean_file(tmp_path, "a\tb\nc\n")
    assert cat.render_file(path, options(show_ends=True, show_tabs=True)) == "a^Ib$\nc$"


def test_show_all_is_nonprinting_ends_and_tabs_together(tmp_path):
    path = lean_file(tmp_path, "a\tb\x01\n")
    assert cat.render_file(path, options(show_all=True)) == "a^Ib^A$"


@pytest.mark.parametrize(
    ("text", "tabs", "nonprinting", "expected"),
    [
        ("a\tb", True, False, "a^Ib"),
        ("a\tb", False, False, "a\tb"),
        ("a\tb", False, True, "a^Ib"),
        ("\x01\x1b", False, True, "^A^["),
        ("\x7f", False, True, "^?"),
        ("\x01", False, False, "\x01"),
        ("λ→∀", True, True, "λ→∀"),
    ],
)
def test_visible_text(text, tabs, nonprinting, expected):
    assert cat.visible_text(text, tabs, nonprinting) == expected


# --- imports, symbols, context ---------------------------------------------------------------


def test_imports_are_listed_with_their_line_numbers():
    lines = ["import Mathlib", "  import Std.Data  ", "-- import Hidden", "importing x", "def a := 1"]
    assert cat.imports_in(lines) == [(1, "Mathlib"), (2, "Std.Data")]


@pytest.mark.parametrize(
    "kind", ["theorem", "lemma", "def", "abbrev", "structure", "inductive", "class", "instance", "opaque", "axiom"]
)
def test_declaration_kinds_are_recognised(kind):
    assert cat.symbols_in([f"{kind} Foo.bar (x : Nat) : Nat := x"]) == [(1, kind, "Foo.bar")]


def test_namespaces_and_sections_are_symbols_too():
    assert cat.symbols_in(["namespace Demo", "section Helpers"]) == [
        (1, "namespace", "Demo"),
        (2, "section", "Helpers"),
    ]


@pytest.mark.parametrize(
    ("line", "name"),
    [("theorem foo: True", "foo"), ("def foo(n : Nat)", "foo"), ("def foo := 1", "foo"), ("  lemma  foo", "foo")],
)
def test_symbol_names_stop_at_punctuation(line, name):
    assert cat.symbols_in([line]) == [(1, line.split()[0], name)]


@pytest.mark.parametrize("line", ["-- theorem foo : True", "theoremfoo", "#eval 1", "  example : True := trivial", ""])
def test_lines_that_declare_nothing_are_ignored(line):
    assert cat.symbols_in([line]) == []


def test_context_marks_the_target_line():
    lines = ["one", "two", "three", "four", "five"]
    assert cat.context_text(lines, 3, 1).splitlines() == ["      2 | two", ">     3 | three", "      4 | four"]


def test_context_is_clipped_at_both_ends_of_the_file():
    lines = ["one", "two", "three"]
    assert [row[-3:] for row in cat.context_text(lines, 1, 5).splitlines()] == ["one", "two", "ree"]
    assert cat.context_text(lines, 3, 5).splitlines()[-1].startswith(">")


# --- summary ---------------------------------------------------------------------------------


def test_summary_counts_lines_imports_symbols_and_sorries(tmp_path):
    lines = ["import A", "theorem x : P := sorry", "def y := sorry; sorry"]

    text = cat.summary_text(tmp_path / "F.lean", lines, None)

    assert "Lines       3" in text and "Imports     1" in text and "Symbols     2" in text
    assert "sorry       3" in text
    assert "Lean" not in text


@pytest.mark.parametrize(
    ("status", "shown"),
    [((0, ""), "Lean        passed"), ((1, "x"), "Lean        failed"), ((127, ""), "Lean        not found")],
)
def test_summary_shows_the_lean_status(tmp_path, status, shown):
    assert shown in cat.summary_text(tmp_path / "F.lean", [], status)


def test_summary_counts_diagnostic_lines_only_for_a_failed_check(tmp_path):
    failed = cat.summary_text(tmp_path / "F.lean", [], (1, "a\nb\nc"))
    passed = cat.summary_text(tmp_path / "F.lean", [], (0, "warning\n"))
    missing = cat.summary_text(tmp_path / "F.lean", [], (127, "not here"))
    assert "Diagnostics 3 lines" in failed
    assert "Diagnostics" not in passed and "Diagnostics" not in missing


# --- running lean -----------------------------------------------------------------------------


def test_run_lean_without_lean_installed(monkeypatch, tmp_path):
    monkeypatch.setattr(cat.shutil, "which", lambda name: None)
    assert cat.run_lean(tmp_path / "F.lean") == (127, "")


def test_run_lean_joins_both_output_streams(monkeypatch, tmp_path):
    monkeypatch.setattr(cat.shutil, "which", lambda name: "/usr/bin/lean")
    seen = {}

    def fake_run(command, **kwargs):
        seen["command"] = command
        return cat.subprocess.CompletedProcess(command, 1, stdout="out\n", stderr="err\n")

    monkeypatch.setattr(cat.subprocess, "run", fake_run)

    assert cat.run_lean(tmp_path / "F.lean") == (1, "out\nerr\n")
    assert seen["command"] == ["lean", str(tmp_path / "F.lean")]


def test_run_lean_that_cannot_start_reports_127(monkeypatch, tmp_path):
    monkeypatch.setattr(cat.shutil, "which", lambda name: "/usr/bin/lean")

    def cannot_start(command, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(cat.subprocess, "run", cannot_start)

    assert cat.run_lean(tmp_path / "F.lean") == (127, "denied")


# --- experiments ----------------------------------------------------------------------------


def test_experiment_files_finds_nested_lean_files_in_order(tmp_project):
    root = tmp_project / "experiments" / "exp-x"
    (root / "Proofs").mkdir(parents=True)
    for name in ["Proofs/B.lean", "A.lean", "notes.md", "Proofs/data.json"]:
        (root / name).write_text("")

    found_root, files = cat.experiment_files("exp-x")

    assert found_root == root.relative_to(tmp_project)
    assert [str(path.relative_to(found_root)) for path in files] == ["A.lean", "Proofs/B.lean"]


def test_unknown_experiment_has_no_files(tmp_project):
    assert cat.experiment_files("nope") == (None, [])


# --- showing output -----------------------------------------------------------------------------


@pytest.mark.parametrize(("text", "printed"), [("a\nb", "a\nb\n"), ("a\nb\n", "a\nb\n"), ("", "\n")])
def test_display_always_ends_with_exactly_one_newline(text, printed, capsys):
    cat.display(text, use_pager=False)
    assert output(capsys) == printed


@pytest.fixture
def pager(monkeypatch):
    """Choose which pagers exist; returns the list of pager runs."""
    runs = []

    def choose(**available):
        monkeypatch.setattr(cat.shutil, "which", lambda name: available.get(name))
        monkeypatch.setattr(cat.subprocess, "run", lambda command, **kwargs: runs.append((command, kwargs)))
        return runs

    return choose


def test_pager_receives_the_text_instead_of_the_terminal(pager, capsys):
    runs = pager(less="/usr/bin/less", more="/usr/bin/more")

    cat.display("body", use_pager=True)

    assert runs == [(["/usr/bin/less"], {"input": "body\n", "text": True, "check": False})]
    assert output(capsys) == ""


def test_more_is_the_fallback_pager(pager):
    runs = pager(more="/usr/bin/more")
    cat.display("body", use_pager=True)
    assert runs[0][0] == ["/usr/bin/more"]


def test_without_any_pager_the_text_is_printed_with_a_notice(pager, capsys):
    runs = pager()

    cat.display("body", use_pager=True)

    captured = capsys.readouterr()
    assert runs == []
    assert captured.out == "body\n"
    assert "no pager found" in captured.err


# --- inspecting one file ------------------------------------------------------------------------


def test_without_inspection_options_a_file_is_just_rendered(tmp_path):
    path = lean_file(tmp_path, "one\ntwo\n")
    assert cat.inspect_file(path, options()) == ("one\ntwo", 0)


def test_imports_and_symbols_sections(tmp_path):
    text, status = cat.inspect_file(lean_file(tmp_path), options(imports=True, symbols=True))

    assert status == 0
    assert "  Imports\n      1  Mathlib\n      2  Std.Data" in text
    assert "namespace  Demo" in text and "theorem    foo" in text and "def        bar" in text
    assert "\n\n  Symbols" in text


def test_files_without_imports_or_symbols_say_so(tmp_path):
    text, _ = cat.inspect_file(lean_file(tmp_path, "-- nothing\n"), options(imports=True, symbols=True))
    assert text.count("[none]") == 2


def test_context_section(tmp_path):
    text, status = cat.inspect_file(lean_file(tmp_path), options(context=5, context_lines=1))

    assert status == 0
    assert text.startswith(f"  Context: {tmp_path / 'Example.lean'}:5")
    assert ">     5 | theorem foo : True := by trivial" in text


def test_context_beyond_the_end_of_the_file_is_an_error(tmp_path):
    text, status = cat.inspect_file(lean_file(tmp_path, "a\nb\n"), options(context=9))
    assert status == 1
    assert text.endswith("line 9 is outside 1-2")


def test_diagnostics_when_lean_is_missing(tmp_path, lean_says):
    lean_says(127)
    text, status = cat.inspect_file(lean_file(tmp_path), options(diagnostics=True))
    assert (text, status) == ("  [error]  Lean was not found on PATH.", 0)


def test_diagnostics_when_lean_has_nothing_to_say(tmp_path, lean_says):
    lean_says(0, "")
    text, _ = cat.inspect_file(lean_file(tmp_path), options(diagnostics=True))
    assert "[ok]      Lean completed without diagnostics." in text


def test_diagnostics_are_shown_under_the_file_name(tmp_path, lean_says):
    lean_says(1, "Example.lean:1:0: error: unknown identifier 'x'\n")
    path = lean_file(tmp_path)

    text, _ = cat.inspect_file(path, options(diagnostics=True))

    assert text == f"  Diagnostics: {path}\nExample.lean:1:0: error: unknown identifier 'x'"


def test_explain_adds_matching_explanations(tmp_path, lean_says, monkeypatch):
    lean_says(1, "error: unknown identifier 'x'\n")
    monkeypatch.setattr("tools.errors.explanations", lambda text: ["Check the name.", "Check imports."])

    text, _ = cat.inspect_file(lean_file(tmp_path), options(explain=True))

    assert "  Explanations\n  [hint]      Check the name.\n  [hint]      Check imports." in text
    assert "Diagnostics:" in text


def test_explain_says_so_when_no_rule_matches(tmp_path, lean_says, monkeypatch):
    lean_says(1, "error: something exotic\n")
    monkeypatch.setattr("tools.errors.explanations", lambda text: [])

    text, _ = cat.inspect_file(lean_file(tmp_path), options(explain=True))

    assert "[info]      No matching human explanation rule found." in text


def test_lean_runs_once_even_when_several_options_need_it(tmp_path, lean_says):
    checked = lean_says(1, "error: x\n")

    cat.inspect_file(lean_file(tmp_path), options(summary=True, diagnostics=True, explain=True))

    assert len(checked) == 1


def test_lean_is_not_run_for_options_that_do_not_need_it(tmp_path, lean_says):
    checked = lean_says()
    cat.inspect_file(lean_file(tmp_path), options(imports=True, symbols=True, context=1))
    assert checked == []


def test_sections_are_separated_by_a_blank_line(tmp_path, lean_says):
    lean_says(0, "")
    text, _ = cat.inspect_file(lean_file(tmp_path), options(summary=True, imports=True))
    assert text.startswith("  File ") and "\n\n  Imports" in text


# --- the command ------------------------------------------------------------------------------


def test_a_file_is_displayed(tmp_path, capsys):
    assert cat.run([str(lean_file(tmp_path, "first\nsecond\n"))]) == 0
    assert output(capsys) == "first\nsecond\n"


def test_nonblank_numbering_and_line_ranges_through_the_command(tmp_path, capsys):
    path = lean_file(tmp_path, "first\n\nsecond\n")
    cat.run([str(path), "-b"])
    assert output(capsys) == "     1\tfirst\n\n     3\tsecond\n"

    cat.run([str(path), "--lines", "3-3"])
    assert output(capsys) == "second\n"


def test_several_files_are_joined_like_cat_and_options_may_come_anywhere(tmp_path, capsys):
    first = lean_file(tmp_path, "first\nmore\n")
    second = lean_file(tmp_path, "second\n", name="Second.lean")

    cat.run([str(first), "--head", "1", str(second)])

    assert output(capsys) == "first\nsecond\n"


def test_inspection_output_for_several_files_is_separated_by_blank_lines(tmp_path, capsys):
    first = lean_file(tmp_path, "import A\n")
    second = lean_file(tmp_path, "import B\n", name="Second.lean")

    cat.run([str(first), str(second), "--imports"])

    assert output(capsys) == "  Imports\n      1  A\n\n  Imports\n      1  B\n"


def test_missing_files_fail_but_the_others_are_still_shown(tmp_path, capsys):
    good = lean_file(tmp_path, "good\n")

    code = cat.run([str(tmp_path / "missing.lean"), str(good)])

    captured = capsys.readouterr()
    assert code == 1
    assert "missing.lean: No such file or directory" in captured.err
    assert captured.out == "good\n"


def test_a_directory_is_not_a_file(tmp_path, capsys):
    assert cat.run([str(tmp_path)]) == 1
    assert "No such file or directory" in capsys.readouterr().err


def test_a_file_that_is_not_utf8_is_reported_not_crashed_on(tmp_path, capsys):
    path = tmp_path / "Binary.lean"
    path.write_bytes(b"\xff\xfe\x00")

    code = cat.run([str(path)])

    captured = capsys.readouterr()
    assert code == 1
    assert "Binary.lean" in captured.err
    assert captured.out == ""


def test_a_failing_inspection_makes_the_command_fail(tmp_path, capsys):
    assert cat.run([str(lean_file(tmp_path, "a\n")), "--context", "5"]) == 1


def test_summary_through_the_command(tmp_path, lean_says, capsys):
    lean_says(0, "")
    cat.run([str(lean_file(tmp_path)), "--summary"])
    assert "Lean        passed" in output(capsys)


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["--head", "-1", "f"], "line counts must be zero or greater"),
        (["--tail", "-1", "f"], "line counts must be zero or greater"),
        (["--context-lines", "-1", "f"], "line counts must be zero or greater"),
        (["--context", "0", "f"], "--context line must be greater than zero"),
        (["--all", "f"], "--all requires --experiment"),
        ([], "provide a file or use --experiment"),
        (["--lines", "5-3", "f"], "line range must start at 1"),
    ],
)
def test_bad_options_exit_with_a_usage_message(arguments, message, capsys):
    with pytest.raises(SystemExit) as stop:
        cat.run(arguments)

    assert stop.value.code == 2
    assert message in capsys.readouterr().err


# --- --experiment -------------------------------------------------------------------------------


@pytest.fixture
def experiment(tmp_project):
    root = tmp_project / "experiments" / "exp-x"
    (root / "Proofs").mkdir(parents=True)
    (root / "Main.lean").write_text("import Proofs.Basic\ntheorem main : True := trivial\n")
    (root / "Proofs" / "Basic.lean").write_text("theorem basic : True := trivial\n")
    return root


def test_experiment_without_files_lists_its_lean_files(experiment, capsys):
    assert cat.run(["--experiment", "exp-x"]) == 0
    assert output(capsys) == "Lean files in experiments/exp-x:\n  Main.lean\n  Proofs/Basic.lean\n"


def test_files_are_resolved_inside_the_experiment(experiment, capsys):
    assert cat.run(["--experiment", "exp-x", "Proofs/Basic.lean"]) == 0
    assert output(capsys) == "theorem basic : True := trivial\n"


def test_absolute_paths_are_left_alone_in_an_experiment(experiment, tmp_path, capsys):
    elsewhere = lean_file(tmp_path, "elsewhere\n")
    cat.run(["--experiment", "exp-x", str(elsewhere)])
    assert output(capsys) == "elsewhere\n"


def test_all_inspects_every_lean_file_of_the_experiment(experiment, capsys):
    assert cat.run(["--experiment", "exp-x", "--all", "--symbols"]) == 0

    out = output(capsys)
    assert "theorem    main" in out and "theorem    basic" in out


def test_unknown_experiment_is_an_error(tmp_project, capsys):
    assert cat.run(["--experiment", "nope"]) == 1
    assert "experiment not found: nope" in capsys.readouterr().err


def test_experiment_without_lean_files(tmp_project, capsys):
    (tmp_project / "experiments" / "empty").mkdir(parents=True)

    assert cat.run(["--experiment", "empty"]) == 0

    assert "no Lean files found in experiment empty" in output(capsys)


def test_all_on_an_experiment_without_lean_files_shows_nothing(tmp_project, capsys):
    (tmp_project / "experiments" / "empty").mkdir(parents=True)
    assert cat.run(["--experiment", "empty", "--all"]) == 0
    assert output(capsys) == ""


def test_main_runs_the_command_on_sys_argv(tmp_path, monkeypatch, capsys):
    path = lean_file(tmp_path, "hello\n")
    monkeypatch.setattr(cat.sys, "argv", ["xlade-cat", str(path)])
    assert cat.main() == 0
    assert output(capsys) == "hello\n"
