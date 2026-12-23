# Test record: part 2, A3 to A17: 14 pass, A15 misses its target

- Spec: `./spec.md`
- Commit: the lines were walked at b049cda, the full check ran at 4a5deb9, on `feature/prism-rebuild-changed-rows`
- Where: Linux 6.18, Python 3.13.18, Node 22.24.0; local engine and Spark
- Recorded by: verifier agent, 2026-12-23

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

Part 1 is at the end. Part 3 (A18) is not built yet.

## make verify
```
PRISM verify summary: commit 4a5deb9 + uncommitted changes, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2136 passed, 15 skipped, 1 warning [1176s]
NOT OBSERVED  skipped python tests               15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             10 golden cases, score 1.00 [2s]
PASS          web build (type check + bundle)     [16s]
PASS          web tests                          461 passed [24s]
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

"Uncommitted changes" is this record only. No Spark test was skipped.

## Fixed after the walk
- The first full check, at b049cda, failed on one test that still had the old limit of 20%. It has 10% now.
- Four cases that only a script outside the repository had tried now have a test: a row of type `A`, inputs from the other
  engine, publish after a failed check, and `read: changes` with LUMEN 0.4.0.
- A first run now says "No earlier run saved which changes it had read".
- The box with the SELECT is as long as its text, and the label "Build all rows again every" has its own line.

## Acceptance lines
The tests ran inside `make verify`. Names without a file are in `tests/test_rebuild_changed.py`. "Both engines" means that
the test passed on the local engine and on Spark. "Extra script" means a script outside the repository, run at the same
commit, for a case that no test covered then.

| # | Status | Evidence |
|---|---|---|
| A3 | PASS | `test_a_model_without_the_setting_keeps_its_files_as_they_were`, and `test_a_model_without_the_setting_is_published_as_before` (`test_model_publish.py`). Extra script: the three seeded models, with the code of part 1 (ed93196) and with this code, on the local engine. YAML, digest and rows are the same. The job config differs only in the time of publishing |
| A4 | PASS | `test_only_the_touched_rows_are_built`, both engines |
| A5 | PASS | `test_a_row_that_moves_to_another_parent_touches_both`, SCD2 and append-only, both engines |
| A6 | PASS | `test_an_input_row_that_is_gone`, `delete_missing` on and off, both engines. The gone row is the only change |
| A7 | PASS | `test_a_key_with_a_blank_part_is_updated_and_not_added_again`, both engines |
| A8 | PASS | `test_a_run_that_fails_in_the_write_is_done_again`, both engines |
| A9 | PASS | Tests and extra scripts, see the next table |
| A10 | PASS | `test_a_proposal_gives_the_same_rows_as_a_full_build` (20 models), `test_sql_that_needs_all_rows_is_refused_in_words` (5 models) and `test_an_input_is_filtered_only_where_the_key_is_always_equal` (`test_sql_reach.py`) |
| A11 | PASS | `test_the_seeded_models_after_200_changes` and `test_history_and_one_input_twice_after_200_changes` (`test_sql_reach.py`), in memory. On tables: `test_random_changes_through_the_engine`, 8 rounds on the local engine and 4 on Spark |
| A12 | PASS | `test_the_check_finds_a_wrong_touches_and_names_the_input`. Extra script: after a failed check, publish is refused with "Check changed rows has not passed for this version of the model and its inputs" |
| A13 | PASS | `test_a_pass_holds_only_for_the_same_text_of_the_model_and_its_inputs` |
| A14 | PASS | `test_changed_rows_wait_for_the_lumen_release_that_builds_them`: "LUMEN can do this from release 0.10.0, and this job uses 0.4.0". For `read: changes`: `test_an_input_that_reads_only_its_changes_is_not_published`, and an extra script with LUMEN 0.4.0. The message says to set Rebuild |
| A15 | FAIL | Target missed: 7.5 s against 14.1 s with 10 lakh rows and 500 changes, so 53% and not less than half. With 1 crore rows it is 34% to 41%. A script measured this earlier (`timings.md`, "Part 2"); it was not measured again for this record |
| A16 | PASS | Seen in the browser, see below |
| A17 | PASS | Seen in the browser, see below |
| A18 | NOT OBSERVED | Part 3 is not built yet |

### A9, case by case

| Case in section 4 | Seen in |
|---|---|
| The first run, or no saved place | `test_only_the_touched_rows_are_built`, both engines |
| A row of type `A` in the change list | Extra script, both engines: "The change list of paninfo says that all its rows may have changed", and now `test_a_run_builds_all_rows_when_the_changes_cannot_be_trusted` |
| A table that was put back to an earlier time | `test_the_table_of_an_input_was_put_back` |
| A new version of the model or of an input | `test_a_run_builds_all_rows_when_the_changes_cannot_be_trusted`, both engines, and the test of A13 |
| Another value of a parameter | `test_a_parameter_with_another_value_builds_all_rows` |
| No `touches`, or no change list | `test_a_run_builds_all_rows_when_the_changes_cannot_be_trusted`, both engines |
| Sample rows | `test_an_input_read_from_sample_rows_builds_all_rows` |
| The other engine's table | Extra script, Spark run with inputs loaded on the local engine: "onetimetransaction was not read from its own table on this engine, now or in the last run", and now `test_an_input_read_from_the_other_engine_builds_all_rows` |
| More than 10% touched | `test_many_touched_rows_build_all_rows`. The test lowers the fixed number of 1,000 rows to 2 |
| Older than `full_every` | `test_all_rows_are_built_again_after_some_days_and_compared` |

## Seen in the running app
The app ran from this commit on the local engine. Its landing, warehouse and specs were in a temp folder. The demo engineer
signed in, and all steps were done in the browser. The source was the synthetic sample database, 40 rows in each table.

**A16, `card_transaction`, Review and publish**
- Setting Rebuild to "Only the changed rows" also set "Merge on the key" and "Remove keys the model no longer produces".
- The page filled in "The rows with the same transaction_id" for `onetimetransaction`. For `paninfo` it filled in a SELECT
  that joins the cards to the transactions.
- Set, saved and opened again: "3 days", and "Wait for the next build of all rows" for `paninfo`. Both were kept. So were
  "7 days" and "Build the rows it touches", with the same SELECT.
- "Turn it on for onetimetransaction" and "Turn it on for paninfo" were there. Each link opened the page with the switch.
  After both change lists were on, the offers were gone.

**A17, the same model**

Both inputs were loaded, and Check changed rows gave "Check passed" after 3 s. Then the model was published and run.
"Simulate source changes" changed the source. In each table two rows changed, two were new and one was gone. Each input
was loaded again from a new file.

| Run | Label in Runs | Text in Runs, between "Audited 4 checks..." and "Merge into..." | Merge |
|---|---|---|---|
| 1, first | All rows built | All rows built. The last run did not save which changes it had read. | 40 inserted |
| 2, nothing changed | 0 of 40 rows built | Nothing changed, so no row was built. | nothing |
| 3, after the changes | 9 of 41 rows built | 9 of 41 rows built. Touched keys: 5 from onetimetransaction, 5 from paninfo. | 2 inserted, 7 updated, 1 removed |
| 4, Build all rows now | All rows built | All rows built. You asked for it. Every other row was already right. | 41 unchanged |

- The numbers of run 3 are right. Worked out from the source database, 10 keys are touched and one of them is gone.
- After runs 3 and 4 the table had the same 41 rows as a join in the source database. Only the 9 rows had a new
  `updated_ts`, and run 4 changed none.

## Also seen
- **Runs does not show a rule that only warns.** After run 3 one transaction has no card, because the card is gone. The rule
  `card_found` warned about it in the app log only.
- The Runs list on the model page cuts long texts. "Show details" gives the full text. The Activity log lists the loads of
  the inputs, but no run of a model.
- The browser console had no error, apart from the usual 401 before the sign-in. The app log had no ERROR line.

## Part 1: A1 and A2 passed
Merge on Spark. The lines were walked at a84b85c, and `make verify` passed at ed93196. The details are in the history of
this file. The tests of part 1 (`tests/test_model_merge.py`) passed again in the run above.

## Not observed, and who checks it
- A15, a new measurement or another target -> domain owner and developer, before the pull request
- 15 skipped Python tests (`anthropic`, `cfn-lint`, `boto3` and `grpc` are not installed) -> developer, on a machine that
  has them, before the pull request
- Secret scan and personal patterns -> developer, `make scrub` with gitleaks and `.scrub-patterns`, before the code is
  copied
- The model page with a Spark run -> developer, before the pull request. The browser runs here used the local engine
- Runs in AWS -> when LUMEN 0.10.0 is there
