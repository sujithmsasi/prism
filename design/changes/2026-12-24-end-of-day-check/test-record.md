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
- A10 to A12 -> walked in part 2 below
- A16 -> verifier agent, with part 3
- 15 skipped tests: 5 need cfn-lint and 10 need packages for live AI, AWS or streaming -> owner, on a machine that has them
- The scans for secrets and personal patterns: the scanner and the pattern file are not here -> owner, before the code is
  copied
- A real database server as the source. Only the sample database was used -> owner, when a test database is there

# Part 2: the check of models

- Spec: `./spec.md`. Part 2 covers A10 to A12, and again A1, A8, A13 and A14
- Commit: the walk was at b3b0fc5, and the full checks at 4635546, on `feature/prism-day-check-models`. The tree was clean
- Where: Linux, Python 3.13.18, Node v22.24.0. Local engine, and Spark for A13
- Recorded by: verifier agent, 2026-12-24

All 7 acceptance lines that were walked pass. The walk was not repeated at 4635546. After b3b0fc5, only the check of
column names in a line changed in the code, and the tests cover it.

## make verify, part 2
Run as `python scripts/verify.py` on 4635546. The Python tests ran in 3 parallel workers.
```
PRISM verify summary: commit 4635546, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2682 passed, 15 skipped, 3 warning [732s]
NOT OBSERVED  skipped python tests               15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             13 golden cases, score 1.00 [2s]
PASS          web build (type check + bundle)     [13s]
PASS          web tests                          565 passed [25s]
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

A first run, on b3b0fc5, ended with RESULT: FAIL: 2 failed in `tests/test_sqlglot_pin.py`, 2678 passed. Commit 7a3dbe7
corrected the SQL of `merchant_activity`. The two saved copies of that SQL in `tests/golden/sqlglot/` were still old. They
were made again in 4635546: only `'R'` to `'refund'`, the digest and four text positions changed. D209 explains it.

## Acceptance lines, part 2
The tests of `tests/test_day_check_models.py` and `tests/test_day_check.py` ran by name, with Spark: 146 passed, none
skipped. The app ran as a copy of the same commit, with synthetic data, and was walked in a browser. For A10, the draft of
`merchant_activity` had its old SQL, with `'R'`. Screenshots are kept outside the repo.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `test_a_model_without_the_setting_stays_as_it_is` and `test_specs_without_the_setting_stay_as_they_are`. The old code (7fb9afe) and the new code gave the same digests for the same specs: 14 objects and 3 models. The seeded `merchant_activity` has a new digest, because its SQL was corrected |
| A8 | PASS | **Check now** gave 17 tables: the objects by source system, then the base models, then the master model. Each had its word. The opened row showed both numbers and both SQL texts. "Need a look" showed 3 of 17 tables. `web/src/pages/dayCheck.test.tsx`: 12 tests passed |
| A10 | PASS | The proposed line was added and saved on the model page. The page then said Different: input 290,911.84, table 418,204.02, difference +127,292.18. `test_a_mistake_in_a_model_is_found_with_the_proposed_total` |
| A11 | PASS | **Propose lines** said "R is not a value of transaction_type". It added "The data has refund and sale. PRISM wrote refund in this line." |
| A12 | PASS | One amount changed at the source, and `onetimetransaction` was loaded again. The word was Behind, with "onetimetransaction has newer data than the last run of this model". The difference was -5.00. After a run, it was Same. `test_an_input_with_newer_data_is_behind` |
| A13 | PASS | `test_both_engines_give_the_same_answer` in both files, for objects and for models, on real Spark. They ran and were not skipped |
| A14 | PASS | `test_the_check_changes_no_table` in both files. In the app's data too: 97 table files were the same before and after a check of all tables |
| A16 | NOT OBSERVED | Part 3, not built yet |

## Mistake found, and corrected in 4635546
A line can name a column that the model's own table does not have. The page then gives a wrong reason, and the word can
be Same.
- To see it: on `card_transaction`, keep the two proposed lines. Add a line with `SUM(amount)` on both sides. The table has
  `signed_amount`, and no `amount`. Save, then check.
- Seen: Same, with "it uses a column that can have sensitive values, so its numbers are not shown".
- Expected: Not checked, with the name of the missing column. `docs/day-check.md` says that a table with a line that does
  not run is never Same.
- `merchant_activity` does the same with `SUM(nope)` on the table side.
- A missing column on the input side was right: Not checked, with the columns that are there.
- Now both sides give that answer. `test_a_wrong_column_of_the_table_is_never_same` failed before the correction.

## Also seen in part 2
- After an edit of the SQL, the word was Not checked: "This model was changed after the run that built its table."
- After a run of the corrected model, the word was Same. A load with nothing new kept it Same.
- When the numbers of the last run already differed, new input data did not hide it. The word stayed Different.
- The proposed lines of `card_transaction` were saved and checked: Same, 40 and 40 rows.
- For `settlement_entry`, PRISM proposed a row count and three totals. They were not checked in the app, because its input had
  no load.
- A line split by currency gave one result for each of 4 currencies. A tolerance of 0.05 allowed 0.05, and not 0.06.
- Two lines with one name were refused, with a clear message. An empty name was refused too.
- `prism day-check` printed the line of the model that differed, and ended with 1.
- A model with no lines also gets the word Behind when its input is newer. The reason says that it names no numbers.
- No page error in the browser. The one 401 came before the sign-in. Two 422 answers were for wrong names, on purpose.
  One more 422 was a mistake in the walk script, and not in the app.

## Not observed in part 2, and who checks it
- A16 -> verifier agent, with part 3
- The note about `day_check` at publish, in the app. No repository was linked. Its test passed -> verifier agent, with part 3
- 15 skipped tests, and the scans for secrets and personal patterns -> owner, as in part 1
