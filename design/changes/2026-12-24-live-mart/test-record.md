# Test record: Part 1, a mart that reads a model live. A1 to A10 pass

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
| A17 | NOT OBSERVED | Later part (part 3) |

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
- A17 -> verifier agent, in the pull request of part 3
- A load of a run group, and a load with the Spark engine, in the browser -> only the tests ran. The author can look at them in the app
