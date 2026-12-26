# Test record: part 3 (A16 and A17) of history in base and master tables

- Spec: `./spec.md`. Part 3 fills the past from the datalake (D217)
- Commit: ed14749 on `feature/prism-fill-history`, clean tree
- Where: Linux, Python 3.13, Node v22. Local engine only in this walk
- Recorded by: verifier agent, 2026-12-24

A17 passed in the browser. A16 is a test, and it passed in the full check. The walk also found faults. See "Faults" below.

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
The verifier did not run it. The main session ran it on ed14749, with Spark. The commit after it, 1fa9dde, has seven small
corrections from this walk. On 1fa9dde these tests ran again, and all passed: 113 tests of the fill on the local engine, 17 on Spark,
439 tests of the modules that use the changed run log, and all 612 web tests.

```
PRISM verify summary: commit ed14749, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                        3322 passed, 15 skipped, 9 warning [1812s]
NOT OBSERVED  skipped python tests                15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)              14 golden cases, score 1.00 [4s]
PASS          web dependencies (missing: npm ci)   [4s]
PASS          web build (type check + bundle)      [21s]
PASS          web tests                           612 passed [39s]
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

## Acceptance lines
The app ran from a copy of the commit, in a new folder outside the repo, with its own tables and the synthetic sample database.
The browser was Chromium, signed in as the engineer. The screenshots are not in the repo.

| # | Local engine | Spark | Evidence |
|---|---|---|---|
| A16 | PASS | PASS | Test `test_the_same_versions_as_a_run_on_each_day` (40 cases) and `test_the_same_versions_on_spark` in `tests/test_fill_history.py`: passed in the full check and again on 1fa9dde |
| A17 | PASS | not asked | Seen in the browser. See A17 below |

**The data**
- `paninfo` and `onetimetransaction` were loaded with **Run now** code on 5 business dates: 2026-10-05, 10-20, 11-10, 12-01 and 12-15.
- Before the loads the source was changed. Card 3 got the countries NL, JP, BR and AU. Card 5 became not active on 12-01. Card 7
  was deleted on 11-10. On 10-20 only a column changed that the models do not use.
- The models were saved and published by a script, not on the page.

**A17. Fill history of `payment_card`**
`payment_card` is a component master with **Keep history** and a surrogate key, over both objects.

| Step | Result | What was seen |
|---|---|---|
| 1. The block on the page | PASS | "The past of this table", with the button **Fill history**, under **Run locally** in the step Review and publish |
| 2. The plan before the start | PASS | First day 2026-10-05, "Each day", "6 builds, less than a minute", and the button "Start 6 builds". By month: 3 builds. From 2026-11-01: 5 builds. All are right. Before the first run: "PRISM can tell the time after the first run of this model" |
| 3. Start, progress, end | PASS | "Filling the past: build 1 of 6 (2026-10-05)", then "build 6 of 6 (the rows of now)". In Runs: "Filled the past from 2026-10-05 with 6 builds: 39 latest rows and 5 old versions in the table". The log has a line for each build |
| 4. The versions of one row | PASS | Card 3 has four versions: NL from 10-05, JP from 11-10, BR from 12-01, AU from 12-15. In the stored table, card 5 has two, and the one version of card 7 ends on 11-10 |
| 5. The block with old versions | PASS | It is gone after the fill. The next run wrote nothing: 39 unchanged, 5 old versions |
| 6. A model with `now()` | PASS | "The past cannot be filled now. In card_clock, NOW() gives another value each day or each run. Use :business_date in its place". **Start** is off |
| 7. Stop | PASS | A model with `:business_date` has 81 builds. After Stop: "Stopped after 47 of 81 builds. The table is as it was before". Card 3 was read before and after, and was the same. The table still has 39 rows and 0 old versions, and no second table stayed. A later fill ran to its end in 24 seconds |
| 8. Run during a fill | PASS | At the top of the page, in sight: "PRISM fills the past of card_daily now (16 of 81 builds are done). Its last build gives the rows of now too. Wait for the end, or stop the fill on the page of the model" |
| 9. A table that ran before | PASS | `card_ran_before` was written once with the time 2026-10-06. It was filled from 2026-12-01. Its rows still start on 10-06. Card 7, which the datalake did not have on 12-01, is kept as an old version up to 12-01 |

## What else was looked at
- **First day too early:** "The datalake has all inputs of this model only since 2026-10-05. Choose that day or a later one".
  **Today:** "Choose a first day before today".
- **A draft:** "Publish the draft first. The past is built with the published model".
- **By month without an earlier run:** `card_first_time` (base) got versions from 10-31, 11-30 and now. A change of 12-01 and
  one of 12-15 give one version, as the guide says for months.
- **Delete during a fill:** refused by the API with the same text as Run (409). The button was not tried.
- **Leave the page and come back:** the progress was there again. Another model ran in the meantime.
- **Width of 1000 px:** the page was not wider than the window.
- **Browser console:** the 401 before each sign-in, and the 409 of what was refused. No other errors. The server had no error 500.

## Faults
None of these fails an acceptance line. Faults 1 to 5, 7 and 8 were corrected after the walk, with tests for 1, 3 and 8, and the block
was looked at again in the browser. Faults 6 and 9 are about the table view of part 1, and stay for now.

1. **The logs of two runs are mixed.** When another model runs during a fill, the lines of the fill go into the log of that
   run, and the fill has no log at all. In the walk, the log of `payment_card` had "2026-11-05 (32 of 81): Merge into
   master.card_daily__fill ... 1240 old versions". The stopped fill of `card_daily` had no **Log** button. From the code:
   `run_log.py` keeps one active log at a time, and says that runs take turns. A fill does not.
   - To repeat: start a fill with many builds, run another model, and open **Log** of both.
2. **The progress and Stop go away after any change on the page.** During a fill, tick a column under **Columns whose change starts
   no new version**. The block is gone, but the fill goes on. Unticking it did not bring the block back. Only loading the page
   again did. From the code: the block is not shown with unsaved changes. The message of Run says "stop the fill on the page of the
   model", but there is no Stop then.
3. **A sentence that is not true for a model with `:business_date`.** The page says "81 builds ... Days without a change in the
   datalake are left out". For this model no day is left out: 80 days and now.
   - To repeat: open **Fill history** of a model that uses `:business_date`.
4. **The bar looks full at the start.** At build 1 of 6 it is one dark grey line over the whole width. Later the done part is
   green on dark grey. It is the plain bar of the browser, not in the colours of PRISM.
5. **The labels touch their fields.** "First day" and "Build the rows of" stand to the left of the fields with no space. On the
   other parts of this page the label is above the field.
6. **The changed value is out of sight in the versions of a row.** The window shows the key, the three history columns, the version
   number and `card_scheme`. For `country` a person must scroll to the right. The times are cut off:
   "2026-12-15T23:59:59.999000+0...".
7. **The guide on `created_ts` can be misread.** It says "a key keeps its `created_ts`". `payment_card` was first written on
   2026-12-24, and after the fill it has 2026-10-05. From the code, the earlier of the two times is taken. The guide can say so.
8. **By month, the first day on the page is not the first day of the table.** The page shows 2026-10-05, and the run says "from
   2026-10-31". The page does not say that the first build is the end of that month.
9. **A deleted card cannot be chosen** in **Show all versions of**: card 7 is not in the list. The guide says to use the query page,
   the window does not.

## Not observed, and who checks it
- A16 -> the full check, by the main session
- The page with the engine Spark -> only the tests with Spark, in the full check
- A time estimate longer than a minute -> only the web tests
- A day that is left out because its checks fail, a model behind, and links to versions -> only the tests in the full check
- A18 to A20 -> verifier agent, in the later parts
