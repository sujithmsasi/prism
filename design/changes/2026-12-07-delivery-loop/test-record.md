# Test record: every change ends in reviewed files and one verify result

- Spec: `./spec.md`
- Commit: `5a5a489` on `feature/prism-ai-sdlc`
- Where: Linux cloud container, Python 3.13, Node 22; local engine (no Spark, Java, gitleaks or AI SDKs)
- Recorded by: verifier steps run by hand, 2026-12-07

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Fresh clone, new virtual environment, `make setup`, then `make verify` (exit code 0):
```
PRISM verify summary: commit 5a5a489, Linux 6.18.44-fc-v1300, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                        680 passed, 21 skipped, 1 warning [73s]
NOT OBSERVED  skipped python tests                21 skipped: 13 x Spark engine not available: PySpark is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'; 2 x cfn-lint is not installed
PASS          web dependencies (missing: npm ci)   [4s]
PASS          web build (type check + bundle)      [10s]
PASS          web tests                           147 passed [9s]
PASS          line endings
NOT OBSERVED  scrub: secrets                      gitleaks is not installed: https://github.com/gitleaks/gitleaks
NOT OBSERVED  scrub: personal patterns            no .scrub-patterns file (or only blank lines): add your personal details, one per line
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
------------------------------------------------------------------------
RESULT: PASS (3 not observed)
```

## make verify on Windows
The person's Windows clone, `python scripts/verify.py` (exit code 0). The header says "uncommitted changes": that clone had local changes, not looked at here.
```
PRISM verify summary: commit fc5f241 + uncommitted changes, Windows 11, Python 3.12.3, Node v22.16.0
========================================================================
PASS          python tests                       684 passed, 21 skipped [456s]
NOT OBSERVED  skipped python tests               21 skipped: 13 x Spark engine not available: Only Java 8 found (C:\Program Files (x86)\; 4 x needs bash and jq; 3 x fake java is a shell script; 1 x fake python is a shell script
PASS          web build (type check + bundle)     [25s]
PASS          web tests                          147 passed [26s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed: https://github.com/gitleaks/gitleaks
PASS          scrub: personal patterns
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
------------------------------------------------------------------------
RESULT: PASS (2 not observed)
```

## Acceptance lines
| # | Status | Evidence |
|---|---|---|
| A1 | PASS | the Linux summary above: fresh clone without `web/node_modules`, `npm ci` ran, exit 0, `RESULT: PASS (3 not observed)` |
| A2 | PASS | `tests/test_scrub_check.py::test_patterns_with_crlf_endings_still_match`, `::test_blank_lines_and_comments_are_not_patterns`, `::test_personal_pattern_found_case_insensitive` pass in the run above |
| A3 | PASS | `tests/test_scrub_check.py::test_committed_env_anywhere_fails` passes in the run above |
| A4 | PASS | `tests/test_verify.py::test_a_required_check_not_observed_is_never_a_pass`; also seen: `--skip-web` with a deliberately broken test gave `RESULT: FAIL`, exit 1, with both web checks NOT OBSERVED |
| A5 | PASS | `tests/test_sdlc_kit.py::test_repo_map_names_every_module` passes; its failure message names the missing module |
| A6 | PASS | Third Windows run, commit `fc5f241`: `RESULT: PASS (2 not observed)`, the Windows summary above. Earlier runs: `f6744c6` FAIL (13 tests, 4 CRLF files in that clone), `43f847f` FAIL (16 UI tests past the 5 s timeout on a slow machine); fixes in `f11b1b3` to `977bbb5` |

## Also seen
- `make scrub` without `.scrub-patterns` exits non-zero with "Scrub check FAILED: personal patterns".
- The 21 skipped tests are not only Spark: 3 need `boto3`, 3 need `anthropic`, 2 need `cfn-lint`.

## Not observed, and who checks it
- Spark tests (13: Windows has only Java 8), AI SDK tests (6), cfn-lint tests (2), bash-based tests on Windows (8) -> platform owner, on a machine with those extras
- Secrets scan (gitleaks) and personal patterns (`.scrub-patterns`) -> platform owner, with `make scrub` before copying out
