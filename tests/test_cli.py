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
