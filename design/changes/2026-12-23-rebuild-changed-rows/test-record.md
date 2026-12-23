# Test record: part 1, A1 and A2 pass

- Spec: `./spec.md`
- Commit: the lines were walked at a84b85c, the full check ran at ed93196, on `feature/prism-model-merge`
- Where: Linux 6.18, Python 3.13.18, Node 22.24.0, Java 21; local engine and Spark (PySpark 4.1.4, Iceberg 1.11.0)
- Recorded by: verifier agent, 2026-12-23

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

Only part 1 of `plan.md` was checked.

## make verify
```
PRISM verify summary: commit ed93196 + uncommitted changes, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2038 passed, 15 skipped, 1 warning [690s]
NOT OBSERVED  skipped python tests               15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             10 golden cases, score 1.00 [2s]
PASS          web build (type check + bundle)     [14s]
PASS          web tests                          454 passed [22s]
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

"Uncommitted changes" is this record only.

## Fixed after the walk
- The full check at a84b85c failed on one error message with a sentence of 24 words. The message is shorter now.
- The Query page counted replaced rows: 40 for `master.merchant_activity`, with 20 in the table. It now counts them
  once (`test_the_query_page_counts_a_replaced_row_once`, seen to fail before the fix).

## Acceptance lines
The test lines come from one run of `python -m pytest -v tests/test_model_merge.py` with Spark on:
`36 passed, 1 warning in 135.67s`. No test in it was skipped.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `test_only_changed_rows_are_written_with_one_merge`, `test_a_table_written_by_the_code_before_is_merged_into` and `test_a_key_with_a_blank_part_is_updated_and_not_added_again` PASSED. Also seen on a table that the code before this branch (6234bbe) wrote, see below |
| A2 | PASS | `test_append_adds_rows_and_reads_none_back`, `test_other_models_load_as_before[None]` (no load block) and `[load1]` (`full`) PASSED |
| A3 to A18 | not built yet | They belong to parts 2 and 3 of `plan.md` |

**A1 on a table from the code before.** The test makes its old table with a function of this branch. So a script also
ran `merchant_activity` with an export of 6234bbe, and then with this branch on the same table:
- Same input: `0 inserted, 0 updated, 20 unchanged, 0 removed`, and no new save.
- Three rows changed: `0 inserted, 3 updated, 17 unchanged, 0 removed`. There was one new save, with 3 rows and 3 row
  deletes. The run log says `MERGE of 3 rows into prism.master.merchant_activity, with their keys in its condition`.
- The table has 20 rows and 20 keys. Only the three rows have a new `updated_ts`, and every `created_ts` is kept.
- The rows equal the local engine's, apart from the two time stamps.

## Seen in the running app
The app ran from this tree, with its landing and warehouse in a temp folder. The demo engineer signed in, and the runs
went through the API. The pages were not opened. The inputs were the synthetic samples, 20 rows each.

| Run of `merchant_activity` | Message, after "Audited 4 checks on the staged result, then published." |
|---|---|
| 1, Spark | Merge into master.merchant_activity: 20 inserted, 0 updated, 0 unchanged, 0 removed; 20 rows in the table. |
| 2, Spark, same day | Merge into master.merchant_activity: 0 inserted, 0 updated, 20 unchanged, 0 removed; 20 rows in the table. |
| 3, Spark, next business date | Merge into master.merchant_activity: 0 inserted, 20 updated, 0 unchanged, 0 removed; 20 rows in the table. |

- Step counts were the same in each run: 20 rows for each of the 6 steps. A run on the local engine gave the same
  counts and the same rows.
- The table had two saves after the three runs, so run 2 saved nothing. Run 3 was one MERGE.
- After the runs, `SHOW TABLES` in the Spark `work` namespace gave no table.
- Run 1 took 16 s, with the start of Spark. Run 2 took 2.6 s.

## Also seen
- `merchant_activity` has the business date in its rows. So its first run on a new date changes every row.
- A change that makes a decimal column wider writes the whole table again, as D191 says. The run message does not say
  so; only the run log does.
- The app log had no ERROR line.

## Not observed, and who checks it
- 15 skipped Python tests (`anthropic`, `cfn-lint`, `boto3` and `grpc` are not installed) -> developer, on a machine
  that has them, before the pull request
- Secret scan and personal patterns -> developer, `make scrub` with gitleaks and `.scrub-patterns`, before the code is
  copied
- The model page and the Runs page in a browser -> developer, before the pull request (Playwright is not installed here)
