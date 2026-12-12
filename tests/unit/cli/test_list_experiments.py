import pytest

from xlade.cli import list_experiments
from xlade.cli.exitcodes import ExitCode


def rows(capsys):
    """The table rows printed by the command, as lists of cells."""
    lines = capsys.readouterr().out.splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip().startswith("Experiment ")) + 2
    return [line.split() for line in lines[start:] if line.strip() and not line.strip().startswith(("Run with", "---"))]


def test_missing_experiments_directory_is_an_environment_error(tmp_project, capsys):
    assert list_experiments.run() == ExitCode.ENVIRONMENT
    assert "No experiments/ directory found" in capsys.readouterr().out


def test_empty_experiments_directory(tmp_project, capsys):
    (tmp_project / "experiments").mkdir()

    assert list_experiments.run() is None

    out = capsys.readouterr().out
    assert "No valid experiments found" in out
    assert "EXPERIMENT_TEMPLATE.md" in out


def test_each_experiment_is_listed_with_status_type_and_modes(make_experiment, capsys):
    make_experiment("exp-a", status="active", type="script-policy", modes=["experimental", "stable"])
    make_experiment("exp-b", status="abandoned", type="lean-policy", modes=["experimental"])

    assert list_experiments.run() is None

    assert rows(capsys) == [
        ["exp-a", "active", "script-policy", "experimental,", "stable"],
        ["exp-b", "abandoned", "lean-policy", "experimental"],
    ]


def test_header_counts_the_experiments_and_names_the_run_command(make_experiment, capsys):
    make_experiment("exp-a")
    make_experiment("exp-b")

    list_experiments.run()

    out = capsys.readouterr().out
    assert "Experiments  (2 found)" in out
    assert "xlade run <experiment-id>" in out


def test_experiments_are_sorted_by_directory_name(make_experiment, capsys):
    for name in ["exp-c", "exp-a", "exp-b"]:
        make_experiment(name)

    list_experiments.run()

    assert [row[0] for row in rows(capsys)] == ["exp-a", "exp-b", "exp-c"]


def test_the_directory_name_is_the_id_shown(make_experiment, capsys):
    make_experiment("exp-a", id="SOMETHING-ELSE")
    list_experiments.run()
    assert rows(capsys)[0][0] == "exp-a"


def test_only_directories_with_a_descriptor_are_listed(make_experiment, tmp_project, capsys):
    make_experiment("exp-a")
    (tmp_project / "experiments" / "no-descriptor").mkdir()
    (tmp_project / "experiments" / "README").write_text("not an experiment\n")
    (tmp_project / "experiments" / "stray.toml").write_text("id = 'x'\n")

    list_experiments.run()

    assert [row[0] for row in rows(capsys)] == ["exp-a"]


def test_unparsable_descriptor_is_listed_as_invalid(make_experiment, capsys):
    broken = make_experiment("exp-broken")
    (broken / "experiment.toml").write_text("this is = = not toml")
    make_experiment("exp-fine")

    assert list_experiments.run() is None

    found = {row[0]: row for row in rows(capsys)}
    assert found["exp-broken"][1:3] == ["invalid", "unknown"]
    assert found["exp-fine"][1] == "active"


def test_missing_fields_get_placeholders(tmp_project, capsys):
    bare = tmp_project / "experiments" / "exp-bare"
    bare.mkdir(parents=True)
    (bare / "experiment.toml").write_text('id = "EXP-BARE"\n')

    list_experiments.run()

    assert rows(capsys) == [["exp-bare", "unknown", "unknown", "none"]]


def test_only_invalid_experiments_still_counts_as_found(make_experiment, capsys):
    (make_experiment("exp-broken") / "experiment.toml").write_text("= =")
    list_experiments.run()
    assert "Experiments  (1 found)" in capsys.readouterr().out


@pytest.mark.parametrize("name", ["exp-with-a-really-long-name-here", "x"])
def test_the_id_column_widens_for_long_names_and_keeps_a_minimum(name, make_experiment, capsys):
    make_experiment(name)
    list_experiments.run()

    header = next(line for line in capsys.readouterr().out.splitlines() if "Status" in line)
    assert header.index("Status") == 2 + max(len(name), 10) + 2


def test_the_status_column_widens_for_long_statuses(make_experiment, capsys):
    make_experiment("exp-a", status="promoted-to-something-long")
    list_experiments.run()

    header = next(line for line in capsys.readouterr().out.splitlines() if "Status" in line)
    assert header.index("Type") - header.index("Status") == len("promoted-to-something-long") + 2
