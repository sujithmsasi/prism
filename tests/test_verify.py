"""scripts/verify.py (D105): the one gate before a change is called done.

These tests cover the verdict rules and the parsers, not a full run (a full run is `make verify` itself).
"""

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"_prism_{name}", REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


verify = _load("verify")


def _step(name, status, required=True):
    return verify.Step(name=name, status=status, required=required)


def test_all_passed_is_pass():
    label, code = verify.verdict([_step("python tests", verify.PASS), _step("web tests", verify.PASS)])
    assert (label, code) == ("PASS", 0)


def test_any_failure_fails():
    steps = [_step("python tests", verify.PASS), _step("web tests", verify.FAIL)]
    assert verify.verdict(steps) == ("FAIL", 1)


def test_a_required_check_not_observed_is_never_a_pass():
    steps = [_step("python tests", verify.PASS), _step("web tests", verify.NOT_OBSERVED)]
    assert verify.verdict(steps) == ("INCOMPLETE", 2)


def test_optional_checks_not_observed_still_pass_but_are_counted():
    steps = [_step("python tests", verify.PASS), _step("secrets", verify.NOT_OBSERVED, required=False)]
    label, code = verify.verdict(steps)
    assert code == 0 and label == "PASS (1 not observed)"


def test_failure_wins_over_not_observed():
    steps = [_step("web tests", verify.NOT_OBSERVED), _step("python tests", verify.FAIL)]
    assert verify.verdict(steps) == ("FAIL", 1)


def test_pytest_summary_counts():
    out = "....\n=== 625 passed, 21 skipped, 1 warning in 82.56s (0:01:22) ===\n"
    assert verify.pytest_counts(out) == {"passed": 625, "skipped": 21, "warning": 1}
    assert verify.pytest_counts("=== 3 failed, 10 passed in 2.0s ===")["failed"] == 3
    assert verify.pytest_counts("no summary") == {}


def test_skip_reasons_are_grouped():
    out = (
        "SKIPPED [3] tests/test_spark_engine.py:108: Spark engine not available: PySpark is not installed. Run: pip\n"
        "SKIPPED [1] tests/test_ai_draft.py:216: could not import 'boto3': No module named 'boto3'\n"
        "SKIPPED [1] tests/test_ai_draft.py:226: could not import 'boto3': No module named 'boto3'\n"
        "SKIPPED tests/test_x.py:1: cfn-lint is not installed\n"
    )
    assert verify.skip_reasons(out) == {
        "Spark engine not available: PySpark is not installed": 3,
        "could not import 'boto3'": 2,
        "cfn-lint is not installed": 1,
    }


def test_vitest_summary_counts():
    out = " Test Files  12 passed (12)\n      Tests  \x1b[1m\x1b[32m140 passed\x1b[39m\x1b[22m (140)\n"
    assert verify.vitest_counts(out) == {"passed": 140}
    assert verify.vitest_counts("      Tests  2 failed | 138 passed (140)") == {"failed": 2, "passed": 138}
    assert verify.vitest_counts("nothing") == {}


def test_crlf_in_the_index_fails_line_endings():
    listing = (
        "i/lf    w/lf    attr/text eol=lf      \tMakefile\n"
        "i/crlf  w/crlf  attr/text eol=lf      \tscripts/x.sh\n"
        "i/-text w/-text attr/-text            \ttools/hadoop/bin/hadoop.dll\n"
    )
    status, details = verify.line_endings_from(listing)
    assert status == verify.FAIL
    assert details == ["scripts/x.sh is stored with CRLF (index i/crlf)"]


def test_crlf_checkout_of_an_lf_file_fails_line_endings():
    listing = "i/lf    w/crlf  attr/text eol=lf      \tscripts/scrub_check.py\n"
    status, details = verify.line_endings_from(listing)
    assert status == verify.FAIL
    assert "checked out with CRLF" in details[0]
    assert "`git checkout -- scripts/scrub_check.py`" in details[0]


def test_several_crlf_checkouts_give_one_fix_command():
    listing = (
        "i/lf    w/crlf  attr/text eol=lf      \tdocker-compose.yml\n"
        "i/lf    w/crlf  attr/text eol=lf      \tskills/a/SKILL.md\n"
    )
    status, details = verify.line_endings_from(listing)
    assert status == verify.FAIL and len(details) == 1
    assert "`git checkout -- docker-compose.yml skills/a/SKILL.md`" in details[0]


def test_crlf_checkout_is_fine_where_attributes_ask_for_it():
    listing = "i/lf    w/crlf  attr/text eol=crlf    \tscripts/setup-spark.ps1\n"
    assert verify.line_endings_from(listing) == (verify.PASS, [])


def test_web_deps_are_stale_when_the_lock_file_is_newer(tmp_path):
    web = tmp_path / "web"
    (web / "node_modules").mkdir(parents=True)
    marker = web / "node_modules" / ".package-lock.json"
    lock = web / "package-lock.json"
    assert verify.web_deps_state(web) == "stale"  # no marker yet
    marker.write_text("{}")
    lock.write_text("{}")
    import os
    os.utime(marker, (1_000, 1_000))
    os.utime(lock, (2_000, 2_000))
    assert verify.web_deps_state(web) == "stale"
    os.utime(marker, (3_000, 3_000))
    assert verify.web_deps_state(web) == "current"


def test_web_deps_missing(tmp_path):
    (tmp_path / "web").mkdir()
    assert verify.web_deps_state(tmp_path / "web") == "missing"


def test_summary_is_plain_ascii_for_windows_consoles():
    steps = [_step("python tests", verify.PASS), _step("secrets", verify.NOT_OBSERVED, required=False)]
    steps[1].detail = "gitleaks is not installed"
    text = verify.summary(steps, header="test header")
    text.encode("ascii")
    assert "NOT OBSERVED" in text and "gitleaks is not installed" in text
    assert text.strip().splitlines()[-1].startswith("RESULT: PASS")
