# Test record: one set of test cases that PRISM and the AWS jobs both pass

- Spec: `./spec.md`
- Commit: 677ab51 on `feature/prism-shared-cases` (tree clean)
- Where: Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0; local engine and Spark (PySpark 4.1.4, Java 21)
- Recorded by: verifier agent, 2026-12-26; A2, A10 and the `make verify` summary added by the author the same day

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
The full run is of commit cdb5adc on `feature/prism-cases-at-publish`. That commit holds every commit of this
branch up to 817e4a4 (the code of 677ab51, `feature/prism-demo` merged in, and the decision's new number) and the
check at publish on top. No full run was made of this branch alone.
```
PRISM verify summary: commit cdb5adc, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       3533 passed, 15 skipped, 7 warning [3853s]
NOT OBSERVED  skipped python tests               15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [16s]
PASS          web tests                          653 passed [32s]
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

## Acceptance lines
Test lines ran one by one, from the repo root, as
`python -m pytest tests/test_shared_cases.py::<name> -q -p no:cacheprovider -m "not spark" --basetemp=<tmp>`.
The table gives the test name and the result line.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `::test_a_case_gives_the_expected_rows` -> `22 passed, 22 deselected in 14.69s`. The 22 that passed are the local engine, one for each case. The 22 left out are the Spark ones. |
| A2 | PASS | Seen by the author after the walk: `python -m pytest tests/test_shared_cases.py -q -p no:cacheprovider` on 677ab51 -> `65 passed in 264.83s`, nothing skipped, so all 22 cases ran on Spark (PySpark 4.1.4, Java 21). In the walk itself one case ran on Spark: `python -m prism cases check --engine spark --case qlik_update_and_delete_in_one_file` -> `PASS  qlik_update_and_delete_in_one_file`, exit code 0, about 31 seconds. |
| A3 | PASS | `::test_the_pack_is_the_one_the_inputs_give` -> `1 passed in 13.69s`. The test leaves `README.md` out, as the inputs do not write it. Seen again by hand: see A10. |
| A4 | PASS | `::test_the_change_stories_end_with_the_value_each_story_names` -> `1 passed in 0.52s`. The test reads the last step of `qlik_change_stories` and of its two sister cases (datalake only, base with history). It takes the values from `data/synthetic/change_stories.py`, the same list `tests/test_change_order.py` uses. |
| A5 | PASS | `::test_an_update_and_its_delete_leave_no_row` -> `1 passed in 0.66s`. Also read: `cases/qlik_update_and_delete_in_one_file/expected/02_base.jsonl` has two rows, payment 0 and payment 2. |
| A6 | PASS | `::test_a_full_file_closes_the_missing_key_in_base_history` -> `1 passed in 0.54s`. |
| A7 | PASS | `::test_a_changed_row_is_named` -> `1 passed in 1.15s`. Also walked with the command on a copy of the pack in `<tmp>`, with `"transit_status":"a"` changed to `"settled"` in `expected/02_base.jsonl`: `python -m prism cases check --case qlik_update_and_delete_in_one_file --folder <tmp>` -> `FAIL  qlik_update_and_delete_in_one_file` then `Step 2 (payment_in_transit__ct_20261130T010000.csv), table base: 2 expected rows are missing, and 2 rows are not expected. Missing: {...,"payment_id":0,...,"transit_status":"settled",...} ...`, exit code 1. The case, the step, the table and the rows are named. |
| A8 | PASS | `::test_the_index_has_the_rules_and_digest_of_each_case` -> `1 passed in 0.46s`. |
| A9 | PASS | `python -m prism cases check` -> 22 lines, all `PASS  <case>`, no `FAIL` line, exit code 0. `index.json` lists 22 cases. Also `::test_the_command_checks_the_pack` -> `1 passed in 1.00s`. |
| A10 | PASS | Seen by the author after the walk, on a spare worktree of 677ab51: one more time zone was added to the list in `data/synthetic/shared_cases.py`, then `python -m prism cases write`. `git status --short` -> the changed input, 7 files of the two cases that load that file (`file_time_zone_codes`, `file_unclear_time_zone_stops`) and `index.json`; no other case changed. In the walk itself: `python -m prism cases write --folder <tmp>/pack_a` -> `Wrote 22 cases to <tmp>/pack_a.`, and `diff -r <tmp>/pack_a shared_cases` -> one line, `Only in shared_cases: README.md`. |

## Also seen
- The A7 test changes a value that two rows of the file have, so the answer names two rows, not one.
- No test or command printed a warning on the local engine. The Spark sample printed the usual Ivy lines and `Unable to load native-hadoop library` on stderr.
- Nothing was written in the worktree. Each command ran with `PYTHONDONTWRITEBYTECODE=1`, the command line with `PRISM_LOG_DIR=<tmp>` (without it `python -m prism` adds lines to `logs/prism-cli.log`), and pytest with `--basetemp=<tmp>`. `git status --porcelain --ignored` gave the same list before and after.
- `make verify` did not run in this walk. The author ran it after the walk; its summary is above.

## Not observed, and who checks it
- The cases on Windows, where the pack is compared byte for byte -> platform owner, on the Windows laptop, with
  `python scripts/verify.py`.
- gitleaks and personal patterns (not installed here, see the summary) -> platform owner, before code leaves the repo.
