"""The CLI reading the experiments that ship in this repository."""

from tests.helpers import REPO_ROOT
from xlade.cli import list_experiments

SHIPPED = sorted(p.name for p in (REPO_ROOT / "experiments").iterdir() if (p / "experiment.toml").is_file())


def test_every_shipped_experiment_is_listed_and_readable(monkeypatch, capsys):
    monkeypatch.chdir(REPO_ROOT)

    assert list_experiments.run() is None

    out = capsys.readouterr().out
    assert f"Experiments  ({len(SHIPPED)} found)" in out
    assert "invalid" not in out
    for name in SHIPPED:
        assert name in out
