"""Check the repo before its code is copied anywhere else (make scrub), and as part of make verify (D105).

Pure standard library so it runs the same on Windows, macOS and Linux. It scans the files git would copy: tracked
files plus new files that are not ignored. Personal patterns live in .scrub-patterns (one per line, gitignored):
your personal email, full name, GitHub username, AWS profile names, machine name. Blank lines and lines starting
with # are ignored, and Windows line endings are fine.

Usage:
    python scripts/scrub_check.py --strict   # before copying out: a missing .scrub-patterns fails
    python scripts/scrub_check.py            # inside make verify: a missing .scrub-patterns is "not observed"
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

PASS = "PASS"
FAIL = "FAIL"
NOT_OBSERVED = "NOT OBSERVED"
INFO = "INFO"

SELF = "scripts/scrub_check.py"
SKIP_DIRS = {".git", "node_modules", ".venv", "warehouse", "landing", "out", "dist", "logs", "__pycache__"}
MAX_BYTES = 5_000_000
MUST_NOT_TRAVEL = {"config.yaml", "settings.local.yaml", ".scrub-patterns", ".claude/settings.local.json"}
LICENCE_FILES = {"LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING"}
HOME_PATH = re.compile(r"(/Users/[A-Za-z0-9._-]+|/home/[A-Za-z0-9._-]+|[A-Za-z]:\\Users\\)")
COPYRIGHT = re.compile(r"(copyright \(c\)|copyright [0-9]{4}|©)", re.I)
ACCOUNT_ID = re.compile(r"\b[0-9]{12}\b")
ACCOUNT_ID_SUFFIXES = (".py", ".ts", ".tsx", ".yaml", ".yml", ".json", ".toml")


@dataclass
class Check:
    name: str
    status: str
    details: list[str] = field(default_factory=list)
    required: bool = True


def read_patterns(path: Path) -> list[str]:
    """Patterns from .scrub-patterns: BOM, CRLF, blank lines and # comments handled."""
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


def _git(root: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return done.stdout


def tracked_files(root: Path) -> list[str] | None:
    out = _git(root, "ls-files", "-z")
    return None if out is None else [p for p in out.split("\0") if p]


def candidate_files(root: Path) -> list[str]:
    """Repo-relative paths (forward slashes) that would be copied: tracked plus new, not ignored."""
    out = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if out is not None:
        return sorted({p for p in out.split("\0") if p and (root / p).is_file()})
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            found.append((Path(dirpath) / name).relative_to(root).as_posix())
    return sorted(found)


def _text(root: Path, rel: str) -> str | None:
    path = root / rel
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


def _grep(root: Path, files: list[str], test, skip=()) -> list[str]:
    hits = []
    for rel in files:
        if rel in skip:
            continue
        text = _text(root, rel)
        if text is None:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if test(line):
                hits.append(f"{rel}:{number}: {line.strip()[:160]}")
    return hits


def check_secrets(root: Path) -> Check:
    exe = shutil.which("gitleaks")
    if not exe:
        return Check("secrets", NOT_OBSERVED, ["gitleaks is not installed: https://github.com/gitleaks/gitleaks"],
                     required=False)
    done = subprocess.run([exe, "detect", "--no-git", "--source", str(root), "--redact"], capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    lines = (done.stdout + done.stderr).strip().splitlines()[-20:]
    return Check("secrets", PASS if done.returncode == 0 else FAIL, lines if done.returncode else [])


def check_patterns(root: Path, files: list[str], strict: bool) -> Check:
    patterns = [p.lower() for p in read_patterns(root / ".scrub-patterns")]
    if not patterns:
        message = "no .scrub-patterns file (or only blank lines): add your personal details, one per line"
        return Check("personal patterns", FAIL if strict else NOT_OBSERVED, [message], required=strict)
    hits = _grep(root, files, lambda line: any(p in line.lower() for p in patterns), skip={".scrub-patterns"})
    return Check("personal patterns", FAIL if hits else PASS, hits)


def check_home_paths(root: Path, files: list[str]) -> Check:
    hits = _grep(root, files, lambda line: HOME_PATH.search(line) is not None, skip={SELF})
    return Check("home-folder paths", FAIL if hits else PASS, hits)


def check_must_not_travel(root: Path) -> Check:
    tracked = tracked_files(root)
    if tracked is None:
        return Check("files that must not travel", NOT_OBSERVED, ["not a git checkout: tracked files unknown"])
    bad = []
    for rel in tracked:
        name = rel.rsplit("/", 1)[-1]
        is_env = name == ".env" or (name.startswith(".env.") and not name.endswith(".example"))
        if is_env or rel in MUST_NOT_TRAVEL:
            bad.append(f"tracked by git and must be removed: {rel}")
    return Check("files that must not travel", FAIL if bad else PASS, bad)


def check_notebooks(root: Path, files: list[str]) -> Check:
    bad = [rel for rel in files if rel.endswith(".ipynb") and '"output_type"' in (_text(root, rel) or "")]
    return Check("notebooks with outputs", FAIL if bad else PASS, [f"clear outputs: {rel}" for rel in bad])


def check_licence(root: Path, files: list[str]) -> Check:
    bad = [f"remove before the copy: {rel}" for rel in files if rel in LICENCE_FILES]
    bad += _grep(root, files, lambda line: COPYRIGHT.search(line) is not None, skip={SELF})
    return Check("licence and copyright", FAIL if bad else PASS, bad)


def check_account_ids(root: Path, files: list[str]) -> Check:
    code = [rel for rel in files if rel.endswith(ACCOUNT_ID_SUFFIXES)]
    hits = _grep(root, code, lambda line: ACCOUNT_ID.search(line) is not None, skip={SELF})
    return Check("possible AWS account IDs (review only)", INFO, hits, required=False)


def run_checks(root: Path, strict: bool) -> list[Check]:
    root = Path(root).resolve()
    files = candidate_files(root)
    return [
        check_secrets(root),
        check_patterns(root, files, strict),
        check_home_paths(root, files),
        check_must_not_travel(root),
        check_notebooks(root, files),
        check_licence(root, files),
        check_account_ids(root, files),
    ]


def report(checks: list[Check]) -> str:
    lines = []
    for check in checks:
        lines.append(f"== {check.name}: {check.status}")
        lines.extend(f"   {d}" for d in check.details[:50])
        if len(check.details) > 50:
            lines.append(f"   ... and {len(check.details) - 50} more")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=Path(__file__).resolve().parents[1], type=Path)
    parser.add_argument("--strict", action="store_true", help="fail when .scrub-patterns is missing")
    args = parser.parse_args(argv)
    checks = run_checks(args.root, args.strict)
    print(report(checks))
    failed = [c for c in checks if c.status == FAIL]
    unseen = [c for c in checks if c.status == NOT_OBSERVED]
    if failed:
        print(f"Scrub check FAILED: {', '.join(c.name for c in failed)}")
        return 1
    note = f" ({len(unseen)} not observed: {', '.join(c.name for c in unseen)})" if unseen else ""
    print(f"Scrub check passed{note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
