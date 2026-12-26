"""make verify (D105): every check a change must pass before anyone calls it done, with one summary to paste.

Runs the Python tests, the AI evals with a stand-in AI (D166), installs the web dependencies when they are missing or older than package-lock.json, builds
the UI (type check and bundle), runs the UI tests, checks line endings and runs the scrub check. Standard library
only, so it works the same on Windows (`python scripts/verify.py`) and wherever `make` exists (`make verify`).

Each check ends as PASS, FAIL or NOT OBSERVED. A check that did not run is NOT OBSERVED, never PASS:
- any FAIL                          -> RESULT: FAIL        (exit 1)
- a required check NOT OBSERVED     -> RESULT: INCOMPLETE  (exit 2)
- otherwise                         -> RESULT: PASS        (exit 0), with optional checks not observed counted
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import scrub_check  # noqa: E402  (same folder; works without the package installed)

PASS = "PASS"
FAIL = "FAIL"
NOT_OBSERVED = "NOT OBSERVED"


@dataclass
class Step:
    name: str
    status: str
    required: bool = True
    detail: str = ""
    seconds: float = 0.0


def verdict(steps: list[Step]) -> tuple[str, int]:
    if any(s.status == FAIL for s in steps):
        return "FAIL", 1
    if any(s.status == NOT_OBSERVED and s.required for s in steps):
        return "INCOMPLETE", 2
    unseen = sum(1 for s in steps if s.status == NOT_OBSERVED)
    return ("PASS" if not unseen else f"PASS ({unseen} not observed)"), 0


def pytest_counts(output: str) -> dict[str, int]:
    """Counts from pytest's last summary line, e.g. '625 passed, 21 skipped, 1 warning in 82.56s'."""
    lines = [line for line in output.splitlines() if re.search(r"\d+ (passed|failed|error)", line)]
    if not lines:
        return {}
    counts = {}
    for number, word in re.findall(r"(\d+) (passed|failed|skipped|errors?|warnings?|xfailed|xpassed|deselected)",
                                   lines[-1]):
        counts[word.rstrip("s") if word in ("errors", "warnings") else word] = int(number)
    return counts


def skip_reasons(output: str) -> dict[str, int]:
    """Group pytest -rs lines ('SKIPPED [3] tests/x.py:12: why') by their reason, most common first."""
    reasons: dict[str, int] = {}
    for match in re.finditer(r"^SKIPPED (?:\[(\d+)\] )?\S+?:\d+: (.+)$", output, re.M):
        reason = match.group(2).strip()
        reason = reason.split(". Run:")[0].split(": No module named")[0][:70]
        reasons[reason] = reasons.get(reason, 0) + int(match.group(1) or 1)
    return dict(sorted(reasons.items(), key=lambda kv: -kv[1]))


def vitest_counts(output: str) -> dict[str, int]:
    """Counts from Vitest's 'Tests  3 failed | 140 passed (143)' line (colour codes removed)."""
    plain = re.sub(r"\x1b\[[0-9;]*m", "", output)
    lines = [line for line in plain.splitlines() if re.match(r"\s*Tests\s+\d+", line)]
    if not lines:
        return {}
    return {word: int(n) for n, word in re.findall(r"(\d+) (passed|failed|skipped|todo)", lines[-1])}


def line_endings_from(listing: str) -> tuple[str, list[str]]:
    """Read `git ls-files --eol`: nothing may be stored with CRLF, and a file whose attributes say eol=lf must not
    be checked out with CRLF (that is what broke shell scripts on Windows)."""
    problems, stale = [], []
    for line in listing.splitlines():
        if "\t" not in line:
            continue
        info, path = line.split("\t", 1)
        fields = info.split()
        index, work = fields[0], fields[1] if len(fields) > 1 else ""
        attrs = " ".join(fields[2:])
        if index in ("i/crlf", "i/mixed"):
            problems.append(f"{path} is stored with CRLF (index {index})")
        elif work in ("w/crlf", "w/mixed") and "eol=lf" in attrs:
            stale.append(path)
    if stale:
        # The repo is fine (stored as LF); this clone wrote these files before .gitattributes asked for LF.
        # git only rewrites a file it thinks changed, so delete them and check them out again.
        names = " ".join(stale)
        problems.append(f"checked out with CRLF though .gitattributes asks for LF: {names}. Fix this clone: "
                        f"delete them, then run `git checkout -- {names}`")
    return (FAIL if problems else PASS), problems


def web_deps_state(web: Path) -> str:
    modules = web / "node_modules"
    if not modules.is_dir():
        return "missing"
    marker = modules / ".package-lock.json"
    lock = web / "package-lock.json"
    if not marker.is_file() or (lock.is_file() and lock.stat().st_mtime > marker.stat().st_mtime):
        return "stale"
    return "current"


def run(name: str, cmd: list[str], cwd: Path, required: bool = True) -> tuple[Step, str]:
    """Run a command, stream its output live and keep a copy for the summary."""
    print(f"\n== {name}: {' '.join(cmd)}  (in {cwd.relative_to(ROOT).as_posix() or '.'})", flush=True)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    start = time.monotonic()
    captured: list[str] = []
    try:
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace")
    except OSError as exc:
        return Step(name, FAIL, required, f"could not start {cmd[0]}: {exc}"), ""
    assert proc.stdout is not None
    for line in proc.stdout:
        sys.stdout.write(line)
        captured.append(line)
    code = proc.wait()
    seconds = time.monotonic() - start
    output = "".join(captured)
    status = PASS if code == 0 else FAIL
    return Step(name, status, required, "" if code == 0 else f"exit code {code}", seconds), output


def python_steps() -> list[Step]:
    try:
        import pytest  # noqa: F401
    except ImportError:
        return [Step("python tests", FAIL, detail='pytest is not installed: run pip install -e ".[dev]"')]
    step, output = run("python tests", [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider"], ROOT)
    counts = pytest_counts(output)
    if counts:
        step.detail = ", ".join(f"{n} {w}" for w, n in counts.items()) + (f"; {step.detail}" if step.detail else "")
    steps = [step]
    if counts.get("skipped"):
        reasons = skip_reasons(output)
        why = "; ".join(f"{n} x {reason}" for reason, n in reasons.items()) or "reasons in the pytest output above"
        steps.append(Step("skipped python tests", NOT_OBSERVED, required=False,
                          detail=f"{counts['skipped']} skipped: {why}"))
    return steps


def eval_counts(output: str) -> str:
    """'Score 1.00 over 10 cases; ...' and 'RESULT: PASS' from `prism eval` into one detail line."""
    score = re.search(r"^Score (\S+) over (\d+) cases?", output, re.M)
    below = len(re.findall(r"^BELOW FLOOR ", output, re.M))
    if not score:
        return ""
    return f"{score.group(2)} golden cases, score {score.group(1)}" + (f", {below} below floor" if below else "")


def eval_step() -> Step:
    """The golden set with the stand-in AI: no key, no network. It proves the AI features' code paths and the
    harness still work; `make eval-live` scores the real model."""
    step, output = run("AI evals (stand-in AI)", [sys.executable, "-m", "prism", "eval", "--no-record"], ROOT)
    detail = eval_counts(output)
    if detail:
        step.detail = detail + (f"; {step.detail}" if step.detail else "")
    return step


def web_steps(skip: bool, install: bool) -> list[Step]:
    names = ["web build (type check + bundle)", "web tests"]
    if skip:
        return [Step(n, NOT_OBSERVED, detail="skipped with --skip-web") for n in names]
    npm = shutil.which("npm")
    if not npm:
        return [Step(n, FAIL, detail="npm not found: install Node.js 20 or newer, or pass --skip-web "
                                     "(the result is then INCOMPLETE, not PASS)") for n in names]
    web = ROOT / "web"
    steps = []
    state = web_deps_state(web)
    if state != "current":
        if not install:
            return [Step(n, NOT_OBSERVED, detail=f"web dependencies {state}; --no-install given") for n in names]
        step, _ = run(f"web dependencies ({state}: npm ci)", [npm, "ci", "--no-audit", "--no-fund"], web)
        steps.append(step)
        if step.status == FAIL:
            return steps + [Step(n, NOT_OBSERVED, detail="npm ci failed") for n in names]
    for name, script in zip(names, (["run", "build"], ["test"])):
        step, output = run(name, [npm, *script], web)
        if script == ["test"]:
            counts = vitest_counts(output)
            if counts:
                step.detail = ", ".join(f"{n} {w}" for w, n in counts.items()) + (f"; {step.detail}" if step.detail else "")
        steps.append(step)
    return steps


def line_endings_step() -> Step:
    try:
        done = subprocess.run(["git", "-C", str(ROOT), "ls-files", "--eol"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", check=True)
    except (OSError, subprocess.CalledProcessError):
        return Step("line endings", NOT_OBSERVED, detail="not a git checkout, or git is not installed")
    status, problems = line_endings_from(done.stdout)
    print("\n== line endings: git ls-files --eol")
    for p in problems:
        print(f"   {p}")
    return Step("line endings", status, detail="; ".join(problems[:5]))


def scrub_steps() -> list[Step]:
    print("\n== scrub check (python scripts/scrub_check.py)")
    checks = scrub_check.run_checks(ROOT, strict=False)
    print(scrub_check.report(checks))
    steps = []
    for check in checks:
        if check.status == scrub_check.INFO:
            continue
        detail = check.details[0] if check.details else ""
        if check.status == FAIL and len(check.details) > 1:
            detail += f" (+{len(check.details) - 1} more above)"
        steps.append(Step(f"scrub: {check.name}", check.status, check.required, detail))
    return steps


def _commit() -> str:
    try:
        done = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, check=True)
        dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain"], capture_output=True, text=True)
        return done.stdout.strip() + (" + uncommitted changes" if dirty.stdout.strip() else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _node_version() -> str:
    node = shutil.which("node")
    if not node:
        return "none"
    try:
        return subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip()
    except OSError:
        return "unknown"


def summary(steps: list[Step], header: str) -> str:
    label, _ = verdict(steps)
    width = max(len(s.name) for s in steps)
    lines = ["", "=" * 72, f"PRISM verify summary: {header}", "=" * 72]
    for s in steps:
        took = f" [{s.seconds:.0f}s]" if s.seconds >= 1 else ""
        lines.append(f"{s.status:<12}  {s.name:<{width}}  {s.detail}{took}".rstrip())
    lines.append("-" * 72)
    lines.append(f"RESULT: {label}")
    return "\n".join(lines).encode("ascii", "replace").decode("ascii")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run every check and print a summary to paste.")
    parser.add_argument("--skip-web", action="store_true", help="skip the UI build and tests (result: INCOMPLETE)")
    parser.add_argument("--no-install", action="store_true", help="do not run npm ci when web deps are missing")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    steps = python_steps()
    steps.append(eval_step())
    steps += web_steps(args.skip_web, not args.no_install)
    steps.append(line_endings_step())
    steps += scrub_steps()

    header = (f"commit {_commit()}, {platform.system()} {platform.release()}, Python {platform.python_version()}, "
              f"Node {_node_version()}")
    print(summary(steps, header))
    return verdict(steps)[1]


if __name__ == "__main__":
    sys.exit(main())
