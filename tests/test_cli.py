import shutil

from prism.cli import main
from tests.conftest import REPO


def test_validate_and_fmt_check(capsys):
    assert main(["validate"]) == 0
    assert main(["fmt", "--check"]) == 0


def test_demo_runs_end_to_end(tmp_path, monkeypatch, capsys):
    shutil.copytree(REPO / "specs", tmp_path / "specs")
    monkeypatch.setenv("PRISM_ROOT", str(tmp_path))
    assert main(["demo"]) == 0
    out = capsys.readouterr().out
    assert "DEMO PASSED" in out
    assert (tmp_path / "warehouse" / "catalog.db").exists()
    assert main(["show", "--limit", "3"]) == 0
