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


def test_serve_command_is_wired():
    from prism.cli import build_parser, cmd_serve

    args = build_parser().parse_args(["serve", "--port", "8100"])
    assert args.func is cmd_serve and args.port == 8100 and args.host == "127.0.0.1"


def test_run_jdbc_object_from_the_cli(tmp_path, monkeypatch, capsys):
    from data.synthetic.sample_db import SAMPLE_URL

    shutil.copytree(REPO / "specs", tmp_path / "specs")
    monkeypatch.setenv("PRISM_ROOT", str(tmp_path))
    monkeypatch.setenv("PRISM_JDBC_EXTRACT_URL", "")
    spec = "specs/finance_accounting/jdbc_extract_system/currency.yaml"
    assert main(["run", "--spec", spec]) == 1
    assert "not set" in capsys.readouterr().out
    monkeypatch.setenv("PRISM_JDBC_EXTRACT_URL", SAMPLE_URL)
    assert main(["run", "--spec", spec]) == 0
    assert "succeeded" in capsys.readouterr().out
    assert main(["run", "--spec", spec, "--full"]) == 0
    assert "skipped_already_loaded" in capsys.readouterr().out
