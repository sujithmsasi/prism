"""scripts/scrub_check.py (D105): the pre-copy check, in Python so it behaves the same on Windows.

Bugs it fixes from the shell version: CRLF line endings in .scrub-patterns made every pattern miss, a blank line
matched every file, a missing .scrub-patterns passed, and only a .env at the repo root was caught.
"""

import importlib.util
import sys
import subprocess
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"_prism_{name}", REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


scrub = _load("scrub_check")

# Built at run time so this file never trips the check it tests.
HOME_PATH = "/ho" + "me/alice/projects"
COPYRIGHT = "Copy" + "right 2026 Example"


def _git_repo(tmp_path: Path, files: dict[str, str | bytes]) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for rel, content in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A", "-f"], check=True)
    return tmp_path


def _status(results, name):
    return next(r for r in results if r.name == name).status


def test_patterns_with_crlf_endings_still_match(tmp_path):
    (tmp_path / ".scrub-patterns").write_bytes(b"alice.example\r\nAlice Person\r\n")
    assert scrub.read_patterns(tmp_path / ".scrub-patterns") == ["alice.example", "Alice Person"]


def test_blank_lines_and_comments_are_not_patterns(tmp_path):
    (tmp_path / ".scrub-patterns").write_text("\n# my details\n   \nalice.example\n\n", encoding="utf-8")
    assert scrub.read_patterns(tmp_path / ".scrub-patterns") == ["alice.example"]


def test_patterns_file_with_a_byte_order_mark(tmp_path):
    (tmp_path / ".scrub-patterns").write_bytes("﻿alice.example\r\n".encode("utf-8"))
    assert scrub.read_patterns(tmp_path / ".scrub-patterns") == ["alice.example"]


def test_personal_pattern_found_case_insensitive(tmp_path):
    root = _git_repo(tmp_path, {"docs/a.md": "mail ALICE.example today\n", "docs/b.md": "clean\n"})
    (root / ".scrub-patterns").write_bytes(b"alice.example\r\n")
    results = scrub.run_checks(root, strict=True)
    check = next(r for r in results if r.name == "personal patterns")
    assert check.status == scrub.FAIL
    assert any("docs/a.md" in line for line in check.details)
    assert not any("docs/b.md" in line for line in check.details)


def test_missing_patterns_file_fails_in_strict_mode_and_is_not_observed_otherwise(tmp_path):
    root = _git_repo(tmp_path, {"a.md": "clean\n"})
    assert _status(scrub.run_checks(root, strict=True), "personal patterns") == scrub.FAIL
    assert _status(scrub.run_checks(root, strict=False), "personal patterns") == scrub.NOT_OBSERVED


def test_patterns_file_with_only_blank_lines_counts_as_missing(tmp_path):
    root = _git_repo(tmp_path, {"a.md": "clean\n"})
    (root / ".scrub-patterns").write_text("\r\n\r\n", encoding="utf-8")
    assert _status(scrub.run_checks(root, strict=True), "personal patterns") == scrub.FAIL


def test_committed_env_anywhere_fails(tmp_path):
    root = _git_repo(tmp_path, {"web/.env": "KEY=1\n", ".env.example": "KEY=\n", "a.md": "clean\n"})
    check = next(r for r in scrub.run_checks(root, strict=False) if r.name == "files that must not travel")
    assert check.status == scrub.FAIL
    assert any("web/.env" in line for line in check.details)
    assert not any(".env.example" in line for line in check.details)


def test_committed_local_settings_fail(tmp_path):
    root = _git_repo(tmp_path, {"config.yaml": "x: 1\n", ".claude/settings.local.json": "{}\n"})
    check = next(r for r in scrub.run_checks(root, strict=False) if r.name == "files that must not travel")
    assert check.status == scrub.FAIL
    assert len(check.details) == 2


def test_home_paths_and_copyright_lines_fail(tmp_path):
    root = _git_repo(tmp_path, {"a.md": f"see {HOME_PATH}\n", "b.py": f"# {COPYRIGHT}\n"})
    results = scrub.run_checks(root, strict=False)
    assert _status(results, "home-folder paths") == scrub.FAIL
    assert _status(results, "licence and copyright") == scrub.FAIL


def test_windows_home_path_fails(tmp_path):
    root = _git_repo(tmp_path, {"a.md": "C:" + "\\Users\\alice\\prism\n"})
    assert _status(scrub.run_checks(root, strict=False), "home-folder paths") == scrub.FAIL


def test_ignored_files_are_not_scanned(tmp_path):
    root = _git_repo(tmp_path, {".gitignore": "logs/\n", "a.md": "clean\n"})
    (root / "logs").mkdir()
    (root / "logs" / "app.log").write_text(f"{HOME_PATH}\n", encoding="utf-8")
    assert _status(scrub.run_checks(root, strict=False), "home-folder paths") == scrub.PASS


def test_binary_files_are_skipped(tmp_path):
    root = _git_repo(tmp_path, {"tool.dll": b"\x00\x01" + HOME_PATH.encode() + b"\x00"})
    assert _status(scrub.run_checks(root, strict=False), "home-folder paths") == scrub.PASS


def test_secrets_scan_is_not_observed_without_gitleaks(tmp_path, monkeypatch):
    root = _git_repo(tmp_path, {"a.md": "clean\n"})
    monkeypatch.setattr(scrub.shutil, "which", lambda name: None)
    assert _status(scrub.run_checks(root, strict=False), "secrets") == scrub.NOT_OBSERVED


def test_clean_repo_passes_and_main_exit_codes(tmp_path, monkeypatch):
    root = _git_repo(tmp_path, {"a.md": "clean\n"})
    (root / ".scrub-patterns").write_text("alice.example\n", encoding="utf-8")
    monkeypatch.setattr(scrub.shutil, "which", lambda name: None)
    assert scrub.main(["--root", str(root), "--strict"]) == 0
    (root / "b.md").write_text("alice.example\n", encoding="utf-8")
    assert scrub.main(["--root", str(root), "--strict"]) == 1


def test_this_repo_passes_its_own_scrub(monkeypatch):
    monkeypatch.setattr(scrub.shutil, "which", lambda name: None)
    failed = [r for r in scrub.run_checks(REPO, strict=False) if r.status == scrub.FAIL]
    assert failed == [], [(r.name, r.details[:5]) for r in failed]
