# Test record: part 1 of the end of day check

- Spec: `./spec.md`. Part 1 covers A1 to A9 and A13 to A15
- Commit: 9f3bfbe on `feature/prism-end-of-day-check` for the acceptance lines, a77467b for `make verify`
- Where: Linux, Python 3.13.18, Node v22.24.0. Local engine, and Spark for A13
- Recorded by: verifier agent, 2026-12-24

All 12 lines of part 1 pass, and `make verify` passes. A first run of it had 5 failures, from a mistake in the new tests.

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Run as `python scripts/verify.py` on a77467b, after the merge of `feature/prism-demo`. The tree was clean. The Python tests
ran in 3 parallel workers (pytest-xdist, outside the repo). The same command on 2d35b75, one test after the other, also
passed: 2546 Python tests and 535 web tests.
```
PRISM verify summary: commit a77467b, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2547 passed, 15 skipped, 3 warning [748s]
NOT OBSERVED  skipped python tests               15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             11 golden cases, score 1.00 [2s]
PASS          web build (type check + bundle)     [13s]
PASS          web tests                          539 passed [24s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed: https://github.com/gitleaks/gitleaks
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file (or only blank lines): add your personal details, one per line
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
------------------------------------------------------------------------
RESULT: PASS (3 not observed)
```

A first run, on 9f3bfbe, ended with RESULT: FAIL: 5 failed in `tests/test_run_groups.py`, 2541 passed. The `sample` fixture of
the new tests left the sample database connected for the tests after it. Commit 2d35b75 corrects the fixture. No product code
changed between 9f3bfbe and 2d35b75.

## Acceptance lines
The tests of `tests/test_day_check.py` ran again by name at this commit, with Spark: 56 passed. The app ran as a copy of the
same code, with synthetic data, and was walked in a browser. Screenshots are kept outside the repo.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `test_specs_without_the_setting_stay_as_they_are`. It looks at the YAML only. So the digests were compared by hand with the commit before this change: the same for all 14 objects |
| A2 | PASS | `test_a_loaded_table_is_the_same_as_its_source`. In the app too: 38 rows and a total for each of 4 currencies, all Same |
| A3 | PASS | `test_a_row_deleted_at_the_source_is_found_with_its_key` |
| A4 | PASS | `test_rows_changed_after_the_load_are_named_as_source_moved`. Not walked in the app |
| A5 | PASS | `test_change_files_leave_out_deleted_keys`. In the app's data too: after a file with a delete, 9 and 9, Same |
| A6 | PASS | `test_not_checked_always_says_why`. On the page, tables with no load said "This table has no load yet. Run it, then check." |
| A7 | PASS | `test_a_second_check_of_the_day_replaces_the_first`. On the page, the new word took the place of the old one, also after a reload |
| A8 | PASS | **Check now** gave 14 tables, by source system, with both numbers and the word. A row deleted in the source gave Different, 38 and 39, with key 2. The filter "Need a look" showed 1 of 14 tables. The CSV and JSON exports had the same numbers. `web/src/pages/dayCheck.test.tsx`: 8 tests passed |
| A9 | PASS | `prism day-check` printed `rows: source 38, datalake 39, difference 1` and ended with 1. When the table was Same it ended with 0. An unknown table ended with 2. `test_cli_ends_with_1_when_a_line_is_different` |
| A10 | NOT OBSERVED | Part 2, not built yet |
| A11 | NOT OBSERVED | Part 2, not built yet |
| A12 | NOT OBSERVED | Part 2, not built yet |
| A13 | PASS | `test_both_engines_give_the_same_answer`, on real Spark. It ran and was not skipped |
| A14 | PASS | `test_the_check_changes_no_table`. In the app's data too: 127 table files were the same before and after a check of all tables |
| A15 | PASS | 0.6 seconds, two times. The goal is under 30 seconds. The table had 1 crore rows, of which 90 lakh are current, with two totals for 4 currencies. This is the time to read the count and the totals of the datalake side on the local engine. Finding the keys that differ is not in it |
| A16 | NOT OBSERVED | Part 3, not built yet |

## Also seen
- A total that differs by 5.00 with the same number of rows was found: Different, on the line of that currency only.
- A file that landed but did not load gave Different, with the name of the file and "See Runs for the reason".
- The setting was made in the spec editor. It was shown as a compatible change, "end of day check changed".
- The table register showed the last word of each table, through the API.
- No page error in the browser. The one 401 came before the sign-in.

## Not observed, and who checks it
- A10 to A12 -> verifier agent, with part 2
- A16 -> verifier agent, with part 3
- 15 skipped tests: 5 need cfn-lint and 10 need packages for live AI, AWS or streaming -> owner, on a machine that has them
- The scans for secrets and personal patterns: the scanner and the pattern file are not here -> owner, before the code is
  copied
- A real database server as the source. Only the sample database was used -> owner, when a test database is there
