import pytest

from xlade.cli import check
from xlade.cli.exitcodes import ExitCode
from xlade.cli.main import dispatch
from xlade.core import lean, runs

V29 = "leanprover/lean4:v4.29.0"
V30 = "leanprover/lean4:v4.30.0"
V32 = "leanprover/lean4:v4.32.2"

# Builds fine, except under v4.32.2, where it reports an error the way Lake does.
SCRIPT = """\
echo "$ELAN_TOOLCHAIN" >> toolchains-seen
case "$ELAN_TOOLCHAIN" in
  *v4.32.2)
    echo "building Foo"
    echo "error: Foo.lean:12:3: unknown identifier 'bar'"
    echo "error: Foo.lean:40:1: another one"
    exit 1;;
esac
echo "Build completed successfully"
"""


@pytest.fixture
def toolchain_workspace(workspace, elan):
    (workspace / "ok.sh").write_text(SCRIPT)
    elan.installed = f"{V29}\n{V30}\n{V32}\n"
    return workspace


def seen(workspace):
    path = workspace / "toolchains-seen"
    return path.read_text().split() if path.exists() else []


def output(capsys):
    return capsys.readouterr().out


# --- results ---------------------------------------------------------------------------


def test_every_toolchain_that_builds_is_reported_as_a_pass(toolchain_workspace, capsys):
    assert check.run("exp-x", ["v4.29.0", "4.30.0"]) == ExitCode.OK

    out = output(capsys)
    assert f"[pass]   {V29}" in out and f"[pass]   {V30}" in out
    assert "The experiment passed under every toolchain." in out
    assert seen(toolchain_workspace) == [V29, V30]


def test_a_failing_toolchain_shows_its_first_error_and_the_rest_still_run(toolchain_workspace, capsys):
    assert check.run("exp-x", ["v4.29.0", "v4.32.2", "v4.30.0"]) == ExitCode.FAILURE

    out = output(capsys)
    assert f"[pass]   {V29}" in out and f"[pass]   {V30}" in out
    assert f"[fail]   {V32}" in out
    assert "error: Foo.lean:12:3: unknown identifier 'bar'" in out
    assert "another one" not in out
    assert f"First failure: {V32}  (1 of 3 did not pass)" in out
    assert seen(toolchain_workspace) == [V29, V32, V30]


def test_the_first_failure_is_the_first_in_the_order_given(toolchain_workspace, capsys):
    (toolchain_workspace / "ok.sh").write_text("exit 1\n")

    check.run("exp-x", ["v4.30.0", "v4.29.0"])

    assert f"First failure: {V30}  (2 of 2 did not pass)" in output(capsys)


def test_a_failure_without_an_error_line_shows_the_last_thing_printed(toolchain_workspace, capsys):
    (toolchain_workspace / "ok.sh").write_text("echo first\necho 'it all went wrong'\nexit 2\n")

    check.run("exp-x", ["v4.29.0"])

    assert "it all went wrong" in output(capsys)


def test_the_script_is_run_once_per_toolchain_and_the_same_one_is_not_repeated(toolchain_workspace):
    check.run("exp-x", ["v4.29.0", "leanprover/lean4:v4.29.0", "4.29.0"])
    assert seen(toolchain_workspace) == [V29]


def test_checking_records_nothing(toolchain_workspace):
    before = (toolchain_workspace / ".xlade" / "last-run").read_text()

    check.run("exp-x", ["v4.29.0", "v4.32.2"])

    assert runs.list_ids() == []
    assert not (toolchain_workspace / ".xlade" / "metrics.json").exists()
    assert (toolchain_workspace / ".xlade" / "last-run").read_text() == before


# --- installing --------------------------------------------------------------------------


def test_a_toolchain_that_is_not_installed_is_installed_first(toolchain_workspace, elan):
    elan.installed = f"{V29}\n"

    assert check.run("exp-x", ["v4.29.0", "v4.30.0", "v4.32.2"]) == ExitCode.FAILURE

    assert elan.installs == [V30, V32]


def test_a_toolchain_elan_cannot_install_is_skipped_not_run(toolchain_workspace, elan, capsys):
    elan.installed = f"{V29}\n"
    elan.install_ok = False

    assert check.run("exp-x", ["v4.30.0", "v4.29.0"]) == ExitCode.FAILURE

    out = output(capsys)
    assert f"[skip]   {V30}" in out and "elan could not install it" in out
    assert f"[pass]   {V29}" in out
    assert seen(toolchain_workspace) == [V29]


def test_missing_elan_stops_before_anything_runs(toolchain_workspace, elan, capsys):
    elan.listing = lean.LeanResult(success=False, returncode=-1, stderr="elan not found on PATH")

    assert check.run("exp-x", ["v4.29.0"]) == ExitCode.DEPENDENCY

    assert "elan not found" in output(capsys)
    assert seen(toolchain_workspace) == []


# --- lean-policy -------------------------------------------------------------------------


def test_a_lean_policy_experiment_runs_its_lake_script_under_each_toolchain(workspace, elan, monkeypatch, capsys):
    elan.installed = f"{V29}\n{V32}\n"
    (workspace / "experiments" / "exp-lean").mkdir()
    (workspace / "experiments" / "exp-lean" / "experiment.toml").write_text(
        'type = "lean-policy"\nentry = "Main.lean"\nallowed_modes = ["experimental"]\n'
    )
    calls = []

    def lake_script(name, cwd=None, passthrough=True, env=None):
        calls.append((name, cwd, passthrough, env))
        return lean.LeanResult(success="v4.29.0" in env["ELAN_TOOLCHAIN"], stderr="error: policy broken")

    monkeypatch.setattr(lean, "run_lake_script", lake_script)

    assert check.run("exp-lean", ["v4.29.0", "v4.32.2"]) == ExitCode.FAILURE

    assert calls == [
        ("enforceReview", "experiments/exp-lean", False, {"ELAN_TOOLCHAIN": V29}),
        ("enforceReview", "experiments/exp-lean", False, {"ELAN_TOOLCHAIN": V32}),
    ]
    assert "error: policy broken" in output(capsys)


# --- what cannot be checked --------------------------------------------------------------


def test_an_experiment_without_an_entry_point_cannot_be_checked(workspace, make_experiment, capsys):
    make_experiment("exp-bare", entry=None)

    assert check.run("exp-bare", ["v4.29.0"]) == ExitCode.CONFIG
    assert "no entry point" in output(capsys)


def test_a_missing_entry_script_is_a_config_error(toolchain_workspace, capsys):
    (toolchain_workspace / "ok.sh").unlink()

    assert check.run("exp-x", ["v4.29.0"]) == ExitCode.CONFIG
    assert "Entry script not found: ok.sh" in output(capsys)


@pytest.mark.parametrize("toolchain", ["", "two words", "v4;rm", "leanprover/lean4:v4.29.0 --force"])
def test_something_that_is_not_a_toolchain_is_a_usage_error(toolchain, toolchain_workspace, elan, capsys):
    assert check.run("exp-x", ["v4.29.0", toolchain]) == ExitCode.USAGE

    assert "Not a toolchain" in output(capsys)
    assert elan.installs == [] and seen(toolchain_workspace) == []


def test_an_unknown_experiment_is_a_usage_error(toolchain_workspace, capsys):
    assert check.run("exp-nope", ["v4.29.0"]) == ExitCode.USAGE
    assert "Experiment not found" in output(capsys)


def test_the_experiments_modes_are_respected(toolchain_workspace, set_mode, capsys):
    set_mode("stable")

    assert check.run("exp-x", ["v4.29.0"]) == ExitCode.FAILURE
    assert "not allowed in mode: stable" in output(capsys)
    assert seen(toolchain_workspace) == []


def test_a_workspace_is_needed(tmp_project, capsys):
    assert check.run("exp-x", ["v4.29.0"]) == ExitCode.ENVIRONMENT


def test_the_command_is_reachable_from_the_cli(toolchain_workspace, capsys):
    assert dispatch(["check", "exp-x", "v4.29.0"]) == ExitCode.OK
    assert dispatch(["check", "exp-x"]) == ExitCode.USAGE


# --- helpers -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("v4.29.0", "leanprover/lean4:v4.29.0"),
        ("4.29.0", "leanprover/lean4:v4.29.0"),
        ("v4.29.0-rc8", "leanprover/lean4:v4.29.0-rc8"),
        ("stable", "leanprover/lean4:stable"),
        ("nightly-2026-01-31", "leanprover/lean4-nightly:nightly-2026-01-31"),
        ("leanprover/lean4:v4.32.2", "leanprover/lean4:v4.32.2"),
        ("someone/fork:v1", "someone/fork:v1"),
    ],
)
def test_short_toolchain_names_are_expanded(given, expected):
    assert check.normalize(given) == expected


def test_the_first_error_line_is_chosen():
    assert (
        check.first_error("compiling\nerror: A.lean:1:1: bad\nerror: B.lean:2:2: worse\n") == "error: A.lean:1:1: bad"
    )


def test_the_error_is_found_whatever_its_case():
    assert check.first_error("Building\nERROR: boom\n") == "ERROR: boom"


def test_without_an_error_line_the_last_line_is_shown():
    assert check.first_error("one\n\n  two  \n\n") == "two"


def test_no_output_is_said_so():
    assert check.first_error("") == "no output"


def test_a_very_long_line_is_cut_short():
    shortened = check.first_error("error: " + "x" * 300)
    assert len(shortened) == 90 and shortened.endswith("...")


def test_check_json_mode_and_standalone_directory_target(toolchain_workspace, tmp_path, monkeypatch, capsys):
    import json

    assert check.run("exp-x", ["v4.29.0", "v4.32.2"], as_json=True) == ExitCode.FAILURE
    payload = json.loads(output(capsys))
    assert payload["target"] == "exp-x"
    assert payload["passed_all"] is False
    assert payload["first_failure"] == V32
    assert payload["results"][0]["passed"] is True
    assert payload["results"][1]["decay_code"] == "C2_IDENTIFIER_DEPRECATION"

    standalone = tmp_path / "standalone_check_pkg"
    standalone.mkdir()
    (standalone / "lean-toolchain").write_text(f"{V29}\n")
    (standalone / "lakefile.toml").write_text('name = "standalone_check_pkg"\n')
    monkeypatch.setattr(
        lean,
        "run_isolated_project_build",
        lambda project_dir, env=None: lean.LeanResult(success=True, returncode=0),
    )
    assert check.run(str(standalone), ["v4.29.0"], as_json=True) == ExitCode.OK
    st_payload = json.loads(output(capsys))
    assert st_payload["mode"] == "standalone"
    assert st_payload["passed_all"] is True
    assert not (standalone / ".xlade").exists()
