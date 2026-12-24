# Test record: part 1 (A1 to A11, A21 and A22) of history in base and master tables

- Spec: `./spec.md`. Part 1 covers A1 to A11, A21 and A22
- Commit: ae07579 on `feature/prism-history-models` for the tests and the walk. 171b628 for `make verify` and a second look at A22
- Where: Linux, Python 3.13.18, Node v22.24.0. Local engine in the app and in the tests of this walk
- Recorded by: verifier agent, 2026-12-24. The second look at A22 and `make verify` are by the author

In the walk A22 failed in one case. That is corrected in 171b628, and the author looked at the same case again in the app.

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS. A11 is marked "timed by the author".

## make verify
Run by the author at 171b628, with the Spark tests. Only this record changed after it.

```
PRISM verify summary: commit 171b628, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       3050 passed, 15 skipped, 9 warning [1182s]
NOT OBSERVED  skipped python tests               15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [4s]
PASS          web build (type check + bundle)     [21s]
PASS          web tests                          602 passed [39s]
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
The tests ran once, without Spark, with 1 worker:
`python -m pytest tests/test_model_history.py tests/test_change_order.py -v -m "not spark" -n 1`.
The result was `89 passed, 1 warning in 69.82s`: 78 in `test_model_history.py` and 11 in `test_change_order.py`.

The same two files have 45 more tests for Spark: 33 and 12. This walk did not
run them. The author ran them, and they are also part of `make verify` below.

The app ran from a new folder outside the repo, with the sample database: 40 transactions and 40 cards, all synthetic. The browser
was Chromium, signed in as the engineer. The screenshots are not in the repo.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `test_specs_that_do_not_use_it_stay_as_they_are` passed. It only looks for the new fields. So the three seeded models were also written with the code before this change (aa30957) and with ae07579: the YAML and the digests were the same |
| A2 | PASS | `test_new_changed_same_gone_and_returned_keys` passed for the local engine in this walk, and for Spark in `make verify` |
| A3 | PASS | The same test runs the same data again. Also seen in the app: a second run of `card_transaction` said "0 inserted, 0 updated, 40 unchanged, 0 removed" |
| A4 | PASS | `test_a_change_of_only_the_left_out_columns_starts_no_version[local]` passed. Also seen in the app, see A4 below |
| A5 | PASS | `test_a_version_starts_at_a_date_of_the_model[local]` and `test_a_returned_key_never_starts_before_its_last_end[local]` passed |
| A6 | PASS | `test_new_logic_corrects_or_starts_versions` passed on the local engine, for `correct` and for `new_version` |
| A7 | PASS | `test_a_model_reads_the_latest_rows_with_the_same_columns[local]` and `test_a_live_mart_and_the_day_check_use_the_latest_rows[local]` passed. Also seen in the app for two marts, see A7 below |
| A8 | PASS | `test_only_the_changed_rows_gives_the_same_versions[local]` passed, with 20 random rounds. The Spark test has only 4 rounds, not the 20 of the spec |
| A9 | PASS | Seen in the browser, for a base table and for a master. See A9 below |
| A10 | PASS | `test_a_base_with_history_closes_a_deleted_key[local]` and `test_a_base_with_history_closes_a_key_that_a_full_file_no_longer_has[local]` passed |
| A11 | Timed by the author | Goal met: about 1.3 times. See A11 below |
| A12 | NOT OBSERVED | Later part (part 2) |
| A13 | NOT OBSERVED | Later part (part 2) |
| A14 | NOT OBSERVED | Later part (part 2) |
| A15 | NOT OBSERVED | Later part (part 2) |
| A16 | NOT OBSERVED | Later part (part 3) |
| A17 | NOT OBSERVED | Later part (part 3) |
| A18 | NOT OBSERVED | Later part (part 4) |
| A19 | NOT OBSERVED | Later part (part 4) |
| A20 | NOT OBSERVED | Later part (part 5) |
| A21 | PASS | `test_what_cannot_work_is_refused` passed for its 10 cases, and `test_what_each_type_allows` for its 6 |
| A22 | PASS | At first it failed in one case: Transaction master and then Component master left Keep history ticked. Corrected, and right in the second look. See A22 below |

**A4. A change of the business date only**
- `merchant_activity`, with `etl_business_date` left out, ran for 2026-12-24 and then for 2026-12-25.
- The second run said "3 corrected in place, because only columns that start no version changed. 3 latest rows and 1 old
  version in the table." The latest versions had the new date. The old version kept its own.

**A7. The models that read the table**
- `country_totals` reads `card_transaction`. Before history: 40 payments in 8 countries, with 82,846.90 for DE. Then one refund of
  DE was raised by 1,000 in the source, and `card_transaction` got its first old version.
- After it: still 40 payments, 81,846.90 for DE, and the other 7 countries as before. So the old version was not counted.
- `scheme_totals` reads `merchant_activity`: 3 merchants, 40 payments and 290,911.84 before. After it: 3, 40 and 289,911.84.

**A9. Keep history for a table that has rows**
- `card_transaction` had 40 rows. After a tick of **Keep history** and **Save draft**, a box came: "Keep the old versions of this
  table?" It said "base.card_transaction has 40 rows now", and that `country_totals` reads this table.
- **Cancel** closed it, and **Keep history and save** saved the draft.
- The next run gave "40 latest rows and 0 old versions". No row was lost. The rows that were looked at start at
  their earlier `updated_ts`.
- After one changed transaction in the source, a load and a run: "40 latest rows and 1 old version".
- **Show all versions of** transaction 2 gave both: 20,158.25 with `Y`, and 19,158.25 with `N` (both negative, as a refund).
  The end of the old one is the start of the new one.
- `merchant_activity` was made a component master, with 3 rows. The box named `scheme_totals`. The business date was left out by
  itself with the tick. The run gave 3 latest rows and 1 old version, because one payment had changed.
- Turning it off again was refused for `card_transaction`. A change of `merchant_activity` to a gold master was refused too.

**A11. The time of the write step, on Spark**
- Timed by the author, not in the walk: 1 crore keys, one machine with 4 cores, 4 GB for Spark, local disk. The table with history
  had 3 crore rows, three versions for each key. Goal: less than twice the time of a table without history.

| The whole write step | Without history | With history |
|---|---|---|
| 500 changed or new rows, 4 rounds | 15.0, 16.7, 15.4 and 15.6 s | 21.2, 22.0, 19.3 and 19.9 s |
| All rows built again, with 1,796 changed and 1,200 gone | 35.6 s | 50.4 s |

- That is about 1.3 times for the 500 rows, and 1.4 times for all rows.
- With Spark's standard memory of 1 GB, both kinds of table ran out of memory at this size in some rounds.

**A22. Each type of a new master, and a new base table**
- Gold master: Keep history is not shown. Transaction master: ticked, and it cannot be changed. Component master: not ticked.
- A new base table: ticked. It was turned off, saved and run. The table then had no history, and the tick was still off after the
  page was opened again.
- **What failed at ae07579:** after **Transaction master**, a choice of **Component master** left Keep history ticked.
- **Second look at 171b628:** gold hidden, transaction ticked and fixed, component not ticked, one after the other in the same
  model. A master whose saved model keeps history stays ticked, because its old versions would be lost.

## Also seen
None of these fails an acceptance line. The points marked *corrected* are changed in 171b628.

- **A 1:1 base table that is turned on later has only the rows of the later files.** The object `chargeback` had 40 rows in the
  datalake, and loads only changes from the source. **Also keep a 1:1 base table** was ticked, with SCD2 as it should, and
  published. **Run now** said "Skipped: nothing new", and the base table had no rows. After one changed row in the source, the
  datalake had 40 latest rows and base had 1. The run said "loaded and reconciled". `merchantinfo` did the same: 10 and 1.
  The page says only "1:1 base table turned on". From the code, it was so before this change too. **Not corrected here.**
- **A live 1:1 base table keeps its setting.** For `paninfo`, which has a base table with SCD1, untick and tick gave SCD1 again.
  This is as the code intends.
- **A column that needs a decision is left out without a question, when the SQL has a wrong name.** With an alias in the SQL that
  does not exist, PRISM left out `age_days` together with `etl_business_date`. With the right alias, it left out only the business
  date, and asked about `age_days`. *Corrected.*
- **The refusal to turn history off** says "base.new_base_payments keeps 0 old versions. Without Keep history the old versions
  would be lost". With 0 old versions, no version would be lost. *Text corrected.*
- **The refusal of a gold master** speaks only of Keep history: "Without Keep history the old versions would be lost, so it cannot
  be turned off." The person changed the type, and on that step there is no Keep history. *Text corrected.*
- **The versions of one row** look the same until the table is scrolled to the side. At 1000 px the changed values, the start, the
  end and `latest_row_indicator` are all out of sight. *Corrected:* the key, the start, the end and the mark now come first.
- **The list in "Show all versions of"** is not in the order of the key: 2, 10, 18, 28 and so on. A row is hard to find. *Corrected.*
  From the code, not tried in the app: the list has only the first 50 latest rows. So another row, or a key that is gone, cannot
  be chosen there. The guide now says to use the query page for these.
- **The confirm box** says "country_totals reads this table. Nothing changes there: they get only the latest rows." It is "they"
  for one model. *Corrected.*
- **The guide** says "Open the model and choose **Edit**". There is no Edit button: the model opens in the designer.
  *Corrected.*
- **The query page** has the word "history" beside `card_transaction`, with 41 rows. The first query has
  `WHERE latest_row_indicator = 'Y'`, and gave 40 rows.
- **Width of 1000 px:** no page was wider than the window: the model designer, the confirm box, the versions, the query page and
  the object editor. The label "Engine: Local" is cut off in its box.
- **Browser console:** the 401 before each sign-in, and the 409 or 422 of what was refused. No other errors.

## Not observed, and who checks it
- 20 random rounds of A8 on Spark -> the test has 4. The author can raise it or say so in the spec
- A12 to A20 -> verifier agent, in the pull requests of the later parts
- A deleted key in a 1:1 base table with history, in the browser -> only the tests ran
- A run with the Spark engine in the browser -> the author
