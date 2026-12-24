# Spec: once a day, a person sees that the numbers are the same from the source to the mart

- Intent: `./intent.md`
- Status: approved 2026-12-24. Changed while part 1 was built: files are read again, and which sources are left out
- Decisions: one new decision for each part, with the next free number when it merges. Relies on D58, D63, D64, D94, D183

## What is compared
A check compares two sides, step by step. For each step it takes a row count and, where named, totals.

| Step | One side | Other side |
|---|---|---|
| Source to datalake, database | `COUNT(*)` and `SUM` on the source table | current rows of the datalake table |
| Source to datalake, files and change files | the files of the business date, read again: the last row of each key | the same keys in the datalake |
| Source to datalake, JSON files, REST API, Kafka and Salesforce | not compared in part 1 | the word is Not checked, with the reason |
| Datalake to base, master and mart | the numbers that the model names for an input | the numbers of the model's own table |

The result of each line is one of five words:

| Word | Meaning |
|---|---|
| **Same** | Count and totals agree |
| **Different** | They do not agree. The page shows by how much |
| **Behind** | An input has newer data than the last run of this table. Run it, then check again. If the numbers of that run differed already, the word is Different |
| **Source moved** | The source has rows that changed after the last load, and they can explain the difference. Load, then check |
| **Not checked** | With the reason: no connection, no load yet, nothing named, or a source that cannot be asked |

"Source moved" needs an incremental extract with a `watermark_column`. PRISM finds the source rows with a later value than the
last load, and leaves them out on both sides. When the numbers then agree, the word is **Source moved**, else **Different**.

Files are read again, not staging, because staging keeps only the last batch on the local engine. A file that landed but did
not load makes the table **Different**.

## Design
- **Spec fields.** Both are left out by default, and then the YAML and the digest stay as they are.
  - Object: `day_check: {totals: [amount], by: currency_code}`. The row count needs no setting.
  - Model: `day_check: {lines: [...]}`. One line names an input and says what must be equal:
    ```yaml
    day_check:
      lines:
        - name: signed_amount
          input: txn
          input_value: SUM(CASE WHEN transaction_type = 'refund' THEN -amount ELSE amount END)
          table_value: SUM(total_signed_amount)
          tolerance: 0
    ```
    `input_where` leaves out input rows that the model leaves out on purpose. `by` gives a column on each side, for one
    result for each value. `tolerance` is an amount, 0 by default.
- **PRISM proposes, a person accepts.** From the SQL of the model (the lineage of D193): a row count when the model has one
  row for each input row, and a total for each amount column that comes from one input. A model line does not copy the logic
  of the model without a look: in the seeded case, copying `'R'` would hide the mistake. So the proposal shows the values
  that the code column really has, and says when a value in the SQL is not one of them. When only one real value can be
  meant, the line gets that one, and the page says so.
- **Amounts are decimals.** A source total is rounded to the scale of the column before it is compared, because some databases
  add decimals as floating point numbers. In the sample database, 63,646.09 comes back as 63,646.090000000004.
- **Core:** new module `prism/core/day_check.py`. `check(settings, domain, business_date, only)` builds the lines, reads
  both sides and saves the result. `propose(settings, spec)` gives the lines for a model. The source side is a new
  function in `prism/connectors/jdbc`, with the same quoting as the extract. The tables are read as Arrow batches, a few
  columns at a time, for both engines.
- **Results** go into a new table `day_check` in `run_control.db`: one row for each table and business date, with its lines
  (both values, difference, word), reason, engine and time. A second check of the same day replaces the first. A small list of up to 20 keys that are
  only on one side is kept for a count that differs, and never the values of the rows.
- **API:** `POST /api/domains/{domain}/day-check`, `GET` of the same path with a date, and one route for the proposal.
- **CLI:** `prism day-check <domain> [--date] [--table]`. It ends with 1 when a line is Different, so a scheduler can see it.
- **UI:** a page **End of day check** under "Run and check". One row for each table, in the order of the data, with both
  numbers and the word. Filter for the ones that need a look. The last 14 days show as small marks. **Check now** runs it.
  The spec editor and the model designer get the setting. The table register shows the last word for each table.
- **Export:** JSON and CSV, `prism-day-check/v1`, next to the register export.
- **AWS (part 3):** the job configs carry `day_check` with compiled SQL for both sides. LUMEN runs it as a job of its own,
  after the last load of the day. A LUMEN release that does not know the field can refuse the spec. So
  publish shows a note, as for `refresh` (D183), and is not refused. The page says "Not checked in AWS yet".

## Acceptance

| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | the seeded specs | they are loaded and saved | YAML and digests are the same as before |
| A2 | test | `onetimetransaction` loaded, `totals: [amount]`, by currency | the check runs | one count and one total for each currency, all Same |
| A3 | test | a row deleted at the source, with an incremental load that ran after it | the check runs | Different by 1, with the key of that row |
| A4 | test | source rows changed after the last load | the check runs | Source moved, with the number of changed rows |
| A5 | test | an object from Qlik change files with a delete, loaded | the check runs | Same: the deleted key is not counted |
| A6 | test | an object with no connection, and one that never loaded | the check runs | Not checked, each with its reason. Never Same |
| A7 | test | a check that ran on the same date before | it runs again | the page has one result for that date, the new one |
| A8 | ui | the page after "Check now" | the steward opens it | tables in the order of the data, both numbers, the word, and the filter |
| A9 | cli | a line that is Different | `prism day-check` runs | it prints the line and ends with 1 |
| A10 | test | `merchant_activity` as seeded, with the proposed total | the check runs | Different by 127,292.18 against the seeded data |
| A11 | ui | the proposal for `merchant_activity` | the engineer opens it | it says that `R` is not a value of `transaction_type` |
| A12 | test | an input loaded again, and the model not run | the check runs | Behind, with the name of the input |
| A13 | test | the same tables on the local engine and on Spark | both are checked | the same words and numbers |
| A14 | test | a check of all tables | it ends | no table has a new save |
| A15 | test | 1 crore rows in the datalake table, two totals | the check runs | the time is written in the test record. Goal: under 30 seconds for the PRISM side |
| A16 | test | a published object and model with `day_check` | the job configs are made | they have the block with SQL for both sides, inside the digest |

## Tests to write first
- A1 to A7, A9, A13, A14: `tests/test_day_check.py`
- A10 to A14 for models: `tests/test_day_check_models.py`, and `web/src/pages/dayCheck.test.tsx` for A11
- A8: `web/src/pages/dayCheck.test.tsx`
- A16: `tests/test_domain_publish.py` and `tests/test_model_publish.py`

## Standards check
- data-standards: totals in decimals, times in UTC, one result for each business date
- datalake-scd2: the check counts current rows (`latest_row_indicator` Y), with the column names from config
- specs-from-the-ui: both settings are in the editors; PRISM proposes the lines
- thin-front-ends: all logic in `day_check.py`
- plain-language: five words, each with what to do next
- company-free: keys are kept, never the values of the rows

## Risks and rollback
- A count or a total on a big source table can read the whole table. So the check runs once a day, totals run only for the
  columns a person named, and a config setting (`day_check.skip_sources`) leaves out the source side of a system.
- Keys can be sensitive. The list of keys follows the sensitive-data rules (D154): a column with a label is masked.
- A line of a model can be wrong itself. In part 2 the page shows both SQL texts, so a person can see what was compared.
- To undo: remove the block from a spec, or revert. No table is changed by the check.

## Not in this spec
See "Not in this intent".
