# Test record: all lines pass

- Spec: `./spec.md`
- Commit: 3294307 on `feature/prism-change-list`
- Where: Linux 6.18, Python 3.13.18, Node 22.24.0, Java 21; local engine and Spark (PySpark 4.1.4, Iceberg 1.11.0)
- Recorded by: verifier agent, 2026-12-22

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

The app ran from an export of this commit, with its landing and warehouse in a temp folder. The browser was Chromium.
Screenshots are in `/tmp/cl-shots/` on the test machine, not in the repo.

## make verify
```
PRISM verify summary: commit 3294307, Linux 6.18.44-fc-v4990, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       1958 passed, 15 skipped, 1 warning [644s]
NOT OBSERVED  skipped python tests               15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             10 golden cases, score 1.00 [2s]
PASS          web dependencies (stale: npm ci)    [5s]
PASS          web build (type check + bundle)     [12s]
PASS          web tests                          442 passed [22s]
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

After this run, only the page changed (see "Fixed after this walk") and the decision number in comments and docs. The
web tests (442 passed), the type check and the web build ran again on the change, and the Python tests without Spark
for the change list, the decision log and the wording (116 passed, 1 skipped). The full `make verify` was not run
again.

## Acceptance lines
The test lines come from one run of `python -m pytest -v tests/test_change_list.py` with Spark on:
`34 passed, 1 warning in 95.37s`. No test in it was skipped.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `test_an_object_without_a_change_list_loads_as_before` PASSED |
| A2 | PASS | `test_the_first_load_writes_one_row_that_says_everything` PASSED |
| A3 | PASS | `test_a_later_load_lists_new_and_changed_keys_with_the_columns` and `test_a_full_file_lists_the_keys_it_no_longer_has` PASSED |
| A4 | PASS | All 6 `spark` tests PASSED, among them `test_spark_writes_the_same_list_from_change_files`, `..._from_full_files[scd2]`, `..._from_full_files[append]` and `test_spark_gives_the_same_net_result_for_odd_changes`. Also seen in the app: Qlik file 2 gave 2 new, 3 changed, 1 gone and `transit_status` (3) on both engines |
| A5 | PASS | `test_a_failed_datalake_save_moves_no_position_and_the_next_run_lists_the_changes` PASSED |
| A6 | PASS | `test_a_save_without_a_list_makes_the_next_load_say_everything` PASSED. Also seen in the app: box off, one load, box on again; the next load showed "All rows may be new or changed" |
| A7 | PASS | `test_a_child_table_has_a_list_with_the_key_of_the_record[0]` and `[2]` PASSED |
| A8 | PASS | `test_rename_and_delete_take_the_list_along` and `test_deleting_an_object_deletes_its_list` PASSED |
| A9 | PASS | In the browser: ticked "Keep a change list" ("Compatible change: change list turned on", one line added, `change_list: true`), then Save draft, Approve and Publish version 2. Loaded "Qlik file 1: Initial" and "Qlik file 2: Changes". The Runs tab shows, newest first: `2 / 3 / 1, transit_status (3)` and `— / — / —, All rows may be new or changed`. Shots `05-box-on`, `06-saved-diff`, `12-runs-after-file-2`. Vitest `changeList.test.tsx`: 7 passed |
| A10 | PASS | `GET /api/objects/finance_accounting/payment_in_transit/changes` gave two loads: `"all": false, "new": 2, "changed": 3, "gone": 1, "columns": [{"name": "transit_status", "rows": 3}]` and `"all": true`. An unknown object gave 404. `test_recent_changes_by_load` and `test_the_page_and_the_query_panel_read_the_list` PASSED |
| A11 | PASS | `test_publish_waits_for_the_lumen_release_that_writes_the_list` PASSED. Seen in the test only, not on a page: no repository was linked |

## Also seen
Fixed after this walk, and seen again in the browser:
- The help text of the Change list card sat at the right edge. It is now under the title.
- The Query page cut two long table names to the same text. The end of a name now always shows.
- The Datalake box and the Change list count "changed" differently: changes in the file, and keys. The card now says
  that a key counts once.
- The Change list now shows the file of each load.

The box off again:
- The published YAML had no `change_list`, and the badge was gone. The next load added nothing, and the card said that
  the list is off. The Query page kept the table.
- After the box was ticked again, a load wrote `A`, and the load after it listed real changes.

Pages, console and log:
- The Query page lists the list table and reads it on both engines. The Data tab shows staging and datalake only.
- The browser console had one error, a 401 on `/api/auth/me` before sign-in. The app log had no ERROR line.

Not from this change:
- The table list on the Query page says 29 rows for the Spark datalake table and 17 for base. A query of the datalake
  table gives 21 rows. The number comes from the snapshot's `total-records`, which seems to count deleted rows too.
- `serve --config <file>` did not use `logging.dir` from that file. The log went to `logs/` under the app's root.
- At 1440 pixels the runs table is wider than its card, so the last columns are cut until you scroll. The second line
  of the Datalake box touches its lower edge.
- `make verify` found old web packages and ran `npm ci`. `web/node_modules` was a link to another checkout. The link
  is now a real folder, and the folder it pointed to is empty.

## Not observed, and who checks it
- 15 skipped Python tests (`anthropic`, `cfn-lint`, `boto3` and `grpc` are not installed) -> developer, on a machine
  that has them, before the pull request
- Secret scan and personal patterns -> developer, `make scrub` with gitleaks and `.scrub-patterns`, before the code is
  copied
- LUMEN writing the same list in AWS -> platform owner, when its release is ready (outside this spec)
