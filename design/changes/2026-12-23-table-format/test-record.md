# Test record: A1 to A10 pass

- Spec: `./spec.md`
- Commit: add60b1 on `feature/prism-table-format`, with no uncommitted changes
- Where: Linux 6.18, Python 3.13.18, Node 22.24.0, Java 21; local engine and Spark
- Recorded by: verifier agent, 2026-12-23

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
```
PRISM verify summary: commit add60b1, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2482 passed, 15 skipped, 1 warning [1480s]
NOT OBSERVED  skipped python tests               15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             11 golden cases, score 1.00 [2s]
PASS          web dependencies (stale: npm ci)    [5s]
PASS          web build (type check + bundle)     [13s]
PASS          web tests                          505 passed [23s]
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

No Spark test was skipped. This record was written after the check.

## Acceptance lines
The full check does not print the names of the Python tests. So `tests/test_table_format.py` also ran once on its own, at the
same commit: 15 passed, none skipped. The test names below are from that run.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `test_a_spec_without_the_setting_stays_as_it_was`. It does not compare digests with the code before this change, so a script did: the YAML of the 14 seeded objects and 3 seeded models, written by 312dada and by add60b1, has the same 17 digests |
| A2 | PASS | Seen in the browser, see below. Also the 6 tests of `tableFormat.test.tsx`, inside `make verify` |
| A3 | PASS | `test_a_model_table_moves_to_format_3_and_never_back`, on Spark. The rows are compared with a format 2 twin after each run. Also seen in the browser |
| A4 | PASS | `test_a_datalake_in_format_3_keeps_the_same_history`: three files on Spark in format 3. The format 2 twin is the local engine, not a second Spark table |
| A5 | PASS | The test of A3 sets the spec back to 2 and builds all rows: the run passes, and the warning comes once. The table is still in format 3 after two more runs that write the whole table. The warning was also seen in the app |
| A6 | PASS | `test_a_new_table_is_made_in_format_3_and_its_change_list_in_2`, on Spark. The base changes twice, then the master builds only the changed rows and is equal to its twin |
| A7 | PASS | Seen in the browser, see below |
| A8 | PASS | `test_the_local_engine_says_that_it_writes_format_2`. Also seen in the app with `paninfo` |
| A9 | PASS | Asked over the API in the running app, see below. Also the 6 publish tests of the same file |
| A10 | PASS | `test_format_3_needs_a_load_that_merges`, for an object with `history: append` and a model with `append` and `full`. Over the API, a model with `full` gave 422: "table format 3 helps only a table with pattern: merge. This one is full, so keep format 2" |

## Seen in the running app
The app ran from a copy of this commit, with its own landing, warehouse and specs. The demo platform admin signed in. The
source was the synthetic sample database. `onetimetransaction` and `paninfo` were loaded on Spark over the API.

**A2, `card_transaction`, Review and publish**
- The seeded model has no load block. After "Declare the load", **Table format** showed Format 2. A run on Spark made the
  table in format 2, with 40 rows.
- Format 3 was picked. "Format 3 cannot be undone" came up, with the four lines of the spec and an empty box. The page had no
  unsaved change, and the saved model had no `table_format`.
- After the tick the page had an unsaved change. After Save draft the saved model had `table_format: 3`.
- Run on Spark passed. The log said: "prism.base.card_transaction is now in Iceberg format 3. No data file was written again.
  The table cannot go back". The API gave format 2 before the run and format 3 after it.

**A7, Query, Spark tables**
- The source was changed and loaded again. The next run merged into the format 3 table: 2 inserted, 6 updated, 33 unchanged.
- The table list and the query both showed 42 rows for `base.card_transaction`, with 42 different keys.
- A join of the two datalake tables gives 41 rows. For key, status, amount and card, all 41 are in the table. The one extra
  row is a transaction that is gone from the source. It stays, because "Remove keys the model no longer produces" was not ticked.

**A9, publish asked for over the API**

Each refusal is a 409. `paninfo` and `card_transaction` were both published in PRISM with format 3.

| Case | Reason given |
|---|---|
| LUMEN 0.10.0, the object and the model | "LUMEN can write it from release 0.11.0, and this job uses 0.10.0" |
| The object on Lambda | "AWS Lambda (PyIceberg) can write only format 2. Pick an engine that runs Spark" |
| The object with Glue 5.0 | "Glue can write it from version 5.1, and this link runs Glue 5.0" |
| The object, with an Athena step in `merchant_activity` that reads it | "Athena cannot read that, and an Athena step reads it in merchant_activity" |
| The model with that Athena step | "paninfo asks for Iceberg table format 3. Athena cannot read that, and it reads it in the step txn_card" |

With LUMEN 0.11.0, the default Glue version and no Athena step, publish passed these checks. It stopped only because no
GitHub token was set.

**More that was seen**
- `paninfo`, Edit spec: the same choice, warning and box. The saved draft was marked Breaking, with "Iceberg table format 2 ->
  3: the tables cannot go back". Approve without the confirmation was refused.
- `paninfo` with format 3: the local run wrote format 2 and said so. The Spark run moved its datalake and base tables to 3.
- `card_transaction` set back to 2: the page said "This table is already in format 3". The run passed, and the log warned that
  the table "stays in Iceberg format 3, though its spec asks for 2".

## Also seen
- **"Simulate source changes" fails with an error 500** on the second call: "UNIQUE constraint failed:
  onetimetransaction.transaction_id". This change does not touch that code. It is fixed on its own branch.
- In the last refusal of A9, "it reads it" did not say clearly who reads what. After this record, that one text was changed to
  "this model reads it with Athena in the step ...". The publish tests passed again; the full check was not run again.
- **`make verify` ran `npm ci`**, because the web packages looked older than the lock file. Where `web/node_modules` is a link
  to the folder of another checkout, this empties that folder and puts a real folder in place of the link.
- The browser console had no error, apart from the usual 401 before the sign-in. The ERROR lines in the app log are from
  "Simulate source changes" and from publish without a GitHub token.

## Not observed, and who checks it
- The warning in a real pull request -> developer, with a test repository, before the first publish. Only tests with a stand-in
  for GitHub ran it
- A run group with a member on Lambda, in the running app -> developer, before the pull request. Only a test ran it
- Format 3 in AWS: Glue 5.1, Athena and Redshift -> developer, when LUMEN 0.11.0 is there
- 15 skipped Python tests, for the reasons in the block above -> developer, on a machine that has these packages, before the
  pull request
- Secret scan and personal patterns -> developer, `make scrub` with gitleaks and `.scrub-patterns`, before the code is copied
