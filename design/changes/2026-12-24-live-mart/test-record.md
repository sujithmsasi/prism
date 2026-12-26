# Test record: part 1 (A1 to A10), part 2 (A11 to A16) and part 3 (A17) of the live mart

- Spec: `./spec.md`. Part 1 covers A1 to A10
- Commit: a90d0b8 on `feature/prism-live-model` for the walk through the app. 95dc5b7 for `make verify`
- Where: Linux, Python 3.13.18, Node v22.24.0. Local engine in the app. Local engine and Spark in the tests
- Recorded by: verifier agent, 2026-12-24

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Run by the author at 95dc5b7, with the Spark tests. The "uncommitted changes" are this record.
```
PRISM verify summary: commit 95dc5b7 + uncommitted changes, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2846 passed, 15 skipped, 5 warning [724s]
NOT OBSERVED  skipped python tests               15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [12s]
PASS          web tests                          578 passed [23s]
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
The tests ran once, with 2 workers: `python -m pytest tests/test_live_mart.py -n 2`. At a90d0b8 the result was `89 passed, 2 warnings in 64.59s`,
with no test skipped. All names below are from this file.

The app ran from a new folder outside the repo, with the sample database: 40 transactions and 40 cards, all synthetic. The browser
was Chromium, signed in as the engineer. The screenshots are not in the repo.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `test_specs_that_do_not_use_it_stay_as_they_are` passed |
| A2 | PASS | Seen in the browser. On `merchant_activity`: **Make a live mart**, ticked `transactions` and `total_signed_amount`, then **Make the draft**. The draft `merchant_activity_live` has the key `merchant_account`, both values, `read: live`, `run_after_load: true`, and one line of the end of day check for each value. PRISM also added `etl_business_date`. The Inputs step shows "Live, from the loaded rows". The switch "Run after each load of an object behind it" is on |
| A3 | PASS | `test_new_rows_show_without_a_run_of_the_master` passed. Also seen in the app: one amount was raised by 1,000 and loaded. MerchantUS had 43240.10 in the live mart, and 42240.10 in the saved master |
| A4 | PASS | `test_the_end_of_day_check_compares_with_the_saved_master` passed. Also seen in the app. Before the master ran: Behind, "merchant_activity has not run since onetimetransaction was loaded. Run merchant_activity, then check." (290,911.84 and 291,911.84). After it ran: Same, 291,911.84 on both sides, and 40 transactions on both sides |
| A5 | PASS | `test_a_refund_a_new_amount_and_a_delete` passed for its 3 cases |
| A6 | PASS | `test_two_models_with_the_same_alias_do_not_mix` passed |
| A7 | PASS | `test_a_model_that_cannot_be_read_live` and `test_a_live_mart_that_cannot_work_is_refused` passed for all their cases. Also seen in the app, for a master that adds rows: "PRISM cannot read payment_log live. It adds rows on each run, so its SQL gives only the rows of one run." |
| A8 | PASS | `test_a_live_mart_that_fails_never_fails_the_load` passed for its cases. Also seen in the app: the followed model `payment_list` was changed to give each key twice, and then the transactions were loaded. The load says Loaded. Below it are "Live mart ran" for `merchant_activity_live` and "Live mart failed" for `payment_list_live`. The page of `payment_list_live` shows the error, and its 4 old rows stayed |
| A9 | PASS | `test_both_engines_give_the_same_rows` passed, with Spark |
| A10 | PASS | Seen in the browser after a load with Run now: "Live. Data up to 11:34 AM" and "It follows merchant_activity", with a link and the time of each object. The read-only viewer saw the same text after a later load, with 11:35 AM |
| A11 | NOT OBSERVED | Later part (part 2) |
| A12 | NOT OBSERVED | Later part (part 2) |
| A13 | NOT OBSERVED | Later part (part 2) |
| A14 | NOT OBSERVED | Later part (part 2) |
| A15 | NOT OBSERVED | Later part (part 2) |
| A16 | NOT OBSERVED | Later part (part 2) |
| A17 | PASS | Seen in part 3. See "Part 3: AWS. A17" below. Nothing ran on LUMEN or AWS |

## Also seen
None of these fails an acceptance line. The first two and the fifth were corrected in 95dc5b7. The author then loaded again in the
app: the load and the page now say "payment_list gives 40 keys more than once, and its table can have only one row for each key.
Correct payment_list." The check says "This model, or a model that it follows, was changed after the run that built its table."
The others are as they were.

- **The reason of a failed run is not plain on the page.** The page and the load both say "Audit failed, nothing published:
  payment_list_key_unique failed." The clear text is only in the run log: "payment_list gives 40 keys more than once, and its
  table can have only one row for each key. Correct payment_list".
- **The end of day check of that failed live mart** says Not checked, "This model was changed after the run that built its table.
  Run it, then check." But the followed model was changed, not this one. And a new run fails again.
- **The Inputs step** shows "base table" and "0 columns" for `merchant_activity`. It is a master with 10 columns. The label and the
  count come from code that was there before this change, but a live mart from this master now shows them.
- **A wrong filter** in Make a live mart shows the words of the database: `Referenced column "nope" not found in FROM clause!
  Candidate bindings: "amount"`.
- **A draft** already says "It runs after each load". Only the published version does.
- **The domain repository card** on a live mart offers to link a repository, to publish the job to AWS. The guide says that this is
  refused for now. The refusal itself was not tried in the app.
- **Width of 1000 px:** no page was wider than the window. In the table of the End of day check, the Check button is partly hidden
  until the table is scrolled to the side. That page was not changed here.
- **Browser console:** only the 401 before each sign-in, and the 409 of the two asks that were refused on purpose. No other errors.

## Not observed, and who checks it
- A11 to A16 -> verifier agent, in the pull request of part 2
- A17 -> seen in part 3, below
- A load of a run group, and a load with the Spark engine, in the browser -> only the tests ran. The author can look at them in the app

# Part 2: rows that wait in staging. A11 to A16

- Spec: `./spec.md`. Part 2 covers A11 to A16. All pass
- Commit: 6bbac5f on `feature/prism-live-staging`, with no uncommitted changes, for the tests and the walk
- Where: Linux, Python 3.13.18, Node v22.24.0. Local engine in the app. Local engine and Spark in the tests
- Recorded by: verifier agent, 2026-12-24

This is the second walk. In the first walk A12 failed: with `bank_transfer`, a full load and its changes waited together, and the
live rows were not the same as the datalake after the load. That is corrected, and the same case was walked again here.

## make verify (part 2)
Run by the author at 5a7c4d1, with the Spark tests. Only this record changed after it.
```
PRISM verify summary: commit 5a7c4d1, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2904 passed, 15 skipped, 5 warning [764s]
NOT OBSERVED  skipped python tests               15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [15s]
PASS          web tests                          585 passed [30s]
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

## Acceptance lines (part 2)
The tests ran once, with 2 workers: `python -m pytest tests/test_live_staging.py -n 2`. The result was
`53 passed, 2 warnings in 107.77s`, with no test skipped. So the two Spark tests ran too. All test names are from this file.

The app ran from a new folder outside the repo, with a new web build. All data was synthetic. The browser was Chromium,
signed in as the engineer. The live marts read the objects with `read: live`. The screenshots are not in the repo.

| # | Status | Evidence |
|---|---|---|
| A11 | PASS | See A11 below |
| A12 | PASS | See A12 below |
| A13 | PASS | See A13 below |
| A14 | PASS | See A14 below |
| A15 | PASS | See A15 below |
| A16 | PASS | Timed by the author: 10 to 12 seconds. See A16 below |

**A11. A batch loaded to staging only**
- `test_the_live_mart_has_the_waiting_rows_and_the_datalake_does_not` passed.
- In the app, `payment_in_transit`: file 1 with Run now, then file 2 with **Load to staging only**.
- The banner said "13 rows wait in staging. One batch waits. It came just now."
- The live mart had 9 payments: 6 initiated, 2 in transit, 1 settled. Before, it had 8, all initiated.
- The datalake and base tables were exactly the same as before, with 8 rows each.
- The page of the live mart said "Live. Data up to 01:03 PM" and "with 13 rows from staging".

**A12. The live rows are the same as the datalake after the load**
- `test_random_changes_give_the_rows_that_the_datalake_will_have` passed for its 10 cases, with 6 rounds in each: 60 rounds.
- `test_random_full_loads_between_changes_give_the_rows_of_the_datalake` passed for its 6 cases, with AWS DMS files.
- In the app, `bank_transfer`: the full load (6 rows) and the changes (8 rows) waited together. The live mart had 7 transfers.
  After **Load the waiting rows**, the datalake had the same 7, with the same amount and status. This case failed before.
- Four more cases with `bank_transfer` were the same too: changes alone, a new full load alone, changes and then a full load,
  and a full load and then changes.
- In the app, `payment_in_transit`: 9 payments in the live mart, and the same 9 in the datalake after the load.

**A13. A batch that failed its staging tests**
- `test_a_batch_that_fails_its_staging_tests_is_never_read` passed.
- In the app, a file of `payment_in_transit` had one wrong amount (`12x.4O`) and one good new row of 999.00.
- The page said "Stopped: tests failed", and no rows waited. The live mart did not change, also after a run by hand.

**A14. A datalake load between two reads of a live run**
- `test_a_load_between_the_two_reads_counts_nothing_twice` passed for both moments.
- In the app, two live marts ran again and again for 45 seconds, while 32 batches loaded: 24 through staging, 8 directly.
  Each batch moved money between 5 payments, so the right total was always 5000.00.
- All 86 live runs gave 5 payments and 5000.00. They saw 33 different states of the data. No run had an error.

**A15. Three waiting batches, then a normal load**
- `test_the_next_load_takes_all_waiting_batches_in_order` passed.
- On Spark, `test_spark_gives_the_same_rows` and `test_spark_full_loads_new_names_and_a_second_try` passed.
- In the app, local engine: three files of `payment_in_transit` waited. A fourth came with Run now. The page showed the four
  files as Loaded, in order, and nothing waited after it.
- The history of payment 20 in the datalake has all four steps: 100.00, 150.00, 175.00 and 200.00.
- Payment 6 was deleted in the second file and came back in the third. Its history shows both.

**A16. The time of a live run**
- Timed by the author, not in the walk, at the final code: 1 crore datalake rows, 500 waiting rows, local Spark with 4 cores.
- Goal: under 60 seconds.

| What ran | 1 GB of Spark memory (the default) | 4 GB |
|---|---|---|
| Live mart, no waiting rows | 10.3 s | 10.1 s |
| Live mart, 500 waiting rows, three runs | 12.3, 10.4 and 10.2 s | 11.6, 10.5 and 9.9 s |
| Load of the waiting rows, and the live mart after it | 65.6 s | 52.4 s |
| Live mart after the load | not run: Spark was out of memory | 8.0 s |

- With 1 GB, Spark ran out of memory once, in the read after the datalake load. A table of this size needs more. The setting is
  `spark.driver.memory` in `config.yaml`.

## The corrected words (part 2)
All were seen in the browser.
- The same file again while it waits: "Skipped: nothing new", and "This file waits in staging already, in batch ..."
- End of day check, the Behind tile: "Load or run it, then check". The row said "13 rows wait in staging. Load the waiting rows,
  then check."
- The banner: "One batch waits. It came just now.", and "3 batches wait. The first one came just now."
- The Runs tab: "Reached the datalake just now".
- The pipeline cards: "1 row".
- At 1440 px the page has no sideways scroll, on the object page, the Runs tab and the live mart page.

## Also seen (part 2)
None of these fails an acceptance line. The first three are corrected after the walk.
- The Log button was cut off in the Runs tab at 1440 px. The file column is narrower now.
- "1 rows in the table" in the run message of a model.
- "The next load takes them to the datalake", with only one row.
- The badge next to the object name says "Skipped: nothing new" after the waiting rows loaded, when the same file was sent again
  while it waited. The skipped file started last. Not changed.
- The Datalake card said "+2 new, 6 changed, 0 unchanged, 1 removed" for a file of 8 rows. A removed row counts as changed too, as
  before this change.

## Second code review (part 2)
No serious finding. Four rare cases were corrected after the walk, each with a test that failed first:
- a delete of a key that is not there, and then an older insert of it
- a second try of a batch that has two changes of one key without a sequence
- a second try on Spark, when the table keeps every row
- a key that showed twice after the history setting changed twice

## Not observed in part 2, and who checks it
- Waiting rows with the Spark engine in the browser -> only the tests ran
- A17 -> seen in part 3, below

# Part 3: AWS. A17

- Spec: `./spec.md`. Part 3 covers A17. It passes
- Commit: 7434cb3 on `feature/prism-live-aws`, with no uncommitted changes, for the tests and the walk
- Where: Linux, Python 3.13.18, Node v22.24.0. Local engine in the app. Local engine and Spark in the tests
- Recorded by: verifier agent, 2026-12-24

**Nothing ran on LUMEN or AWS.** PRISM made the job configs, and this walk read them in the publish preview. No pull request was
opened. The domain was linked to a made-up repository, `acme/finance-assets`, and PRISM had no GitHub token. So each preview said
"Could not compare with the repository".

## make verify (part 3)
Run by the author at 2fa4919, with the texts that were corrected after the walk.

```text
PRISM verify summary: commit 2fa4919, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2932 passed, 15 skipped, 10 warning [977s]
NOT OBSERVED  skipped python tests               15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [18s]
PASS          web tests                          587 passed [34s]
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

## Acceptance line (part 3)
The tests ran once, with 2 workers: `python -m pytest tests/test_live_job.py -n 2`. The result was `29 passed, 6 warnings in 40.37s`,
with no test skipped. So the Spark test ran too.

The app ran from a new folder outside the repo, with a new web build. All data was synthetic. The browser was Chromium,
signed in as the engineer. The screenshots are not in the repo.

| # | Status | Evidence |
|---|---|---|
| A17 | PASS | The 29 tests passed. Also seen in the app, in the steps below |

Two live marts were used. `payments_by_status_live` reads the object `payment_in_transit` live. `merchant_activity_live` was made
with **Make a live mart**, and follows the master `merchant_activity`.

**1. Without waiting rows, LUMEN 0.3.1**
- Both previews could be published. The inputs were only objects: `payment_in_transit` for the first mart, and
  `onetimetransaction` and `paninfo` for the second.
- Both had the note about `read: live` and `run_after_load`, and the note that the scheduler starts the job.
- In both job configs, each input had `read: current`. There was no `compiled.live`, and no `input_read:live` in `requires`.
- The digest was made again from `compiled`, and it was the same.
- `day_check.inputs` of `merchant_activity_live` names `master.merchant_activity`.

**2. The datalake step of `payment_in_transit` set to Every 30 minutes, LUMEN 0.3.1**
- It was set with **Change start** in the browser. The page named `payments_by_status_live` as a live mart to publish again.
- The preview of the object said "This cannot be published". The reason names release 0.13.0 and the release of the job, 0.3.1.
- The preview of `payments_by_status_live` gave its reason too, with the same two releases. **Open pull request** was off in both.
- The job config of this mart now had `read: live`, `compiled.live` with one entry, and `input_read:live` in `requires`.
- The digest was a new one, and it was right. Without the entry in `live`, the digest is a different one. So `live` is inside it.
- The preview of `merchant_activity_live` was exactly the same as in step 1.

**3. The same, with the domain on LUMEN 0.13.0**
- The release was changed in **Edit domain**. All three previews could be published.
- The job config of the object had `split.datalake.every_minutes` 30.

**4. Back to Right after staging, and LUMEN 0.3.1**
- All three previews were exactly the same as in step 1.

**5. Followed models**
- The preview of `merchant_activity` said "These live marts have the SQL of this model in their jobs: merchant_activity_live.
  Publish them again after this model, so that they use its new version."
- A live mart that follows a model with only a draft was refused in the preview: "input model open_payments is not published in
  finance_accounting: publish it first". **Open pull request** was off.

**6. The page**
- At 1440 px and at 390 px the object page had no sideways scroll: with each choice, and while the start was changed.
- Browser console: only the 401 before the sign-in, and the 409 of the refused draft. No other errors.

## Also seen (part 3)
None of these fails A17. The first four and the refusal of a draft were corrected after the walk. The author then saw the title
and the label again in the browser, at 1440 px and at 390 px. The others are as they were.
- **Two titles for the same thing.** A refused object says "This cannot be published". A refused live mart says "Check before
  publishing", as all its notes do. Only the text and the button show that it is refused.
- **The label "Default"** is for how the job starts. But it stands just before "Datalake step", so it can look like the label of
  that step. It still says "Default" when the step is set to every 30 minutes. At 390 px the two are alone on one line.
- **The reason on the object** does not say where to change the datalake step. The reason on the live mart does.
- **The note about older releases** also shows on LUMEN 0.13.0: "Older LUMEN releases do not know these". That release has to know
  `read: live`.
- **Two notes say almost the same thing**, one about `freshness_tier` and one about `read: live`. The marks around the field names
  show as plain text.
- **The preview of the refused object** has no CloudFormation file. The preview of the refused live mart has one.
- **The refusal of a draft** starts with a small letter, and "input model" is not plain.
- **At 390 px** the name of the new branch goes up to the edge of the preview, and its hyphen before "v1" is cut off. This part was
  not changed here.

## Not observed in part 3, and who checks it
- Any run in LUMEN or AWS: the job of a live mart, the clock of the datalake step, and the SQL in `live` -> the LUMEN team, after
  release 0.13.0 exists
- A comparison with a real repository, and a real pull request -> the author, with a GitHub token
- Publish itself, for the refused jobs. Only the preview and its button were seen in the app -> the author
- `runtime.live_since` in `config.yaml`. The release on the domain was used -> only the tests ran
