# End of day check

Decisions: D204, D209, D210. Code: `prism/core/day_check.py`, `prism/core/day_check_models.py`, `prism/core/day_check_job.py`,
`prism/connectors/jdbc/extract.py`, `web/src/pages/DayCheckPage.tsx`, `web/src/components/DayCheck.tsx`,
`web/src/pages/ModelDayCheck.tsx`.

Once a day, a person sees for each table whether its numbers agree with what it is made from. The datalake is compared with
the source. Each base, master and mart table is compared with its inputs.

## The datalake: what it compares

| Source | One side | Other side |
|---|---|---|
| Database (`jdbc`) | the source table, asked now | the current rows of the datalake table |
| Files, new and changed rows | the files of the business date, read again: the last row of each key | the same keys in the datalake |
| Full files | the last full file, read again | all current rows of the datalake table |
| Change files (Qlik, AWS DMS) | the last change of each key, without deleted keys | the same keys in the datalake |
| A table that keeps every landed row | all rows of the files of the business date | the rows with that business date |
| JSON files, REST API, Kafka, Salesforce | not compared yet | the page says so |

Every object gets a row count, with no setting. For a total, name the column on the object, in the editor under
**Datalake > End of day check**:

```yaml
day_check:
  totals: [amount]
  by: currency_code      # optional: one total for each currency
```

- A total needs a number column that goes to the datalake.
- With more than 200 values in the `by` column, or a sensitive one, there is one total for all rows.
- Capital letters and accents do not make a new value, because many databases see `eur` and `EUR` as one.
- The total of a sensitive column is not split, and it is left out when the column is set to `hide`.
- A source total is rounded to the decimals of its column. Some databases add decimals as floating point numbers.

## Models: what they compare
A model has no numbers to compare until a person names them. On the model page, under **Review and publish > End of day
check**, each line has two pieces of SQL that must give the same number:

```yaml
day_check:
  lines:
  - name: total_signed_amount
    input: txn
    input_value: SUM(CASE WHEN txn.transaction_type = 'refund' THEN -txn.amount ELSE txn.amount END)
    table_value: SUM(total_signed_amount)
    input_where: txn.status = 'settled'                    # optional: the rows that the model keeps on purpose
    by: {input: currency_code, table: currency}            # optional: one result for each value
    tolerance: 0.05                                        # optional: up to this far apart is still the same
```

- The input is read as the model reads it: the current rows, the filter of the input, and the parameters of the last run.
- **Propose lines** reads the SQL of the model. It proposes a row count when the model has one row for each input row, and a
  total for each amount that comes from one input. Nothing is set before a person adds it.
- A line that copies a mistake of the model hides it. So PRISM looks at the data for each text value in the SQL, such as `'R'`.
  When the column does not have it, the page says so and names the values that are there. When only one of them can be meant,
  such as `refund`, the proposed line has that one.
- PRISM also names each condition that can leave rows out, and says why a column gets no line. An average, for example, cannot
  be added up. When there are many conditions, PRISM cannot tell which one is for which amount, so a person checks that.
- An amount with a division gets `tolerance: 0.01`, because each row is rounded.
- A model that adds rows on each run is compared by the rows of its last run.
- A merge can keep the rows of earlier runs, while a parameter such as the business date decides which rows a run reads. Such
  a table is **Not checked**, because the input of one run cannot give all its rows. `delete_missing: true` makes it possible.
- A line with a column that is set to `hide` is left out. A line with a column that is set to `mask` is not split. It can only
  have a `SUM` or a `COUNT` over all rows, with no condition. A label also reaches the models that are built on the column.
  When PRISM cannot follow the SQL of a model, each of its columns gets the strictest label of the inputs.

**Behind** means that an input has rows that changed after the last run of the model. A load that found nothing new does not
count. A model with no lines can be Behind too. If the numbers already differed at the last run, the word is **Different**,
because a new run does not correct that.

A live mart (D211) is compared with the saved table of the model that it follows. There, Behind means that the followed model
has not run since the last load, or that a value differs and its last run explains it. The reasons are in `docs/live-mart.md`.

A model table shows its numbers of now. So it is checked for the day its inputs were last loaded for. The check reads the
model that the last good run built: the saved draft, or the published one. When both were changed after that run, the word is
**Not checked** until the next run. A change of only the lines needs no new run. A draft that never ran is not on the page.

## The words

| Word | Meaning | What to do |
|---|---|---|
| **Same** | Rows and totals agree | Nothing |
| **Different** | They do not agree, or the last file or extract of the day did not load | Open the table, and look at the numbers and keys |
| **Source moved** | Rows changed in the source after the last load, and they are the only difference | Load again, then check |
| **Not checked** | The reason is next to the table | See the reason |
| **Behind** | An input of the model has newer data than its last run | Run the model, then check |

"Source moved" needs an incremental extract, because PRISM finds the changed rows by the watermark column. For a full
extract PRISM cannot know, so the word is Different, with the advice to load again.

A database shows only its numbers of now. So a database table is checked for the day of its last load, and not for an
earlier day.

A check waits for a load that is running in PRISM. It then reads the table as it was at that moment, so a later load does
not disturb it. An empty file of changes says nothing. An empty full file says that the source has no rows, so it is
Different.

## What it keeps

One result for each table and business date, in `warehouse/_prism/run_control.db`. A second check of the same day replaces
the first. When the counts differ, up to 20 keys that only one side has are kept. No other value of a row is kept. A
sensitive key column is masked or hidden, as set in `sensitive_data`.

## How to run it

- The page **End of day check** under Run and check: **Check now** for all tables, **Check** for one.
- `python -m prism day-check <domain> [--date 2026-12-23] [--table <name>] [--format text|csv|json] [--out <file>]`.
  It ends with 1 when a table is Different, and with 2 when it could not start. Without a date it uses today (UTC).
  A name can have its layer: `--table master.merchant_activity`.
- `POST /api/domains/{domain}/day-check` with `business_date` and `tables`, and `GET` of the same path with `date`.
- `POST /api/domains/{domain}/models/day-check-lines` with a model spec gives the proposed lines. It saves nothing.
- Export: `GET /api/domains/{domain}/day-check/export?format=csv|json`, contract `prism-day-check/v1`.

## Limits

- A check asks the source for a count and the named totals. On a big table this can read the whole table. Leave out a busy
  source with `day_check.skip_sources` in `config.yaml`.
- Landed files with more than 10 lakh rows in total are not read again. Keys are compared one by one up to the same number.
- The SQL of a line runs in PRISM with DuckDB, also for tables that Spark wrote. A line that does not run is named, and the
  table is then never Same.
- The page and `python -m prism` check the tables of this PRISM. Tables in AWS are checked by LUMEN, see below.
- A spec with `day_check` can be published, with a note: an older LUMEN release can refuse a field it does not know.

## In AWS: what LUMEN needs

LUMEN does not run the check yet. Release 0.12.0 is proposed. The job config of an object or a model with `day_check` already
has a `day_check` block (contract `prism-day-check-job/v1`). In a run group, each member has its own. A table without the
setting has no block, and so has a source in `day_check.skip_sources`.

An object has one SQL text for each side:

| Part | Meaning |
|---|---|
| `source.kind` | `database`: run `source.sql` on the source. `landed_files`: run it on Spark, over the view `landed_rows` |
| `source.rows` | Which landed rows are in the view, see below |
| `target` | `target.table` is the table, and `target.sql` reads it as the view `table_rows` |
| `lines` | The name of each number, its column in the result (`value`), and its decimals. Round both sides to these |
| `split`, `max_groups` | The column behind `group_value`, and its type. With more values than `max_groups` on a side, add them to one total |

Rows of `landed_rows`, with the types and the `key_hash` that a load gives them:
- `last_full_file`: the last full file of the business date. One row for each key, the last one.
- `last_row_of_each_key`: the keys in the files of the business date. For each, the last row, also from a later file.
- `last_change_of_each_key`: the same for change files, in the order of the sequence column. Rows with the old values
  (`op_type` `B`) are not in the view. A delete stays in it. A change that is older than the last one in the table is left out.
- `all_rows`: all rows of the files of the business date, also the ones with the old values.

Values of `group_value` from a database are first read as the type of `split`. Spaces at the ends go, and an empty text is
blank. Groups that become the same are added together.

A model has two SQL texts for each line. `source_sql` reads the input by its alias, with the same view as `compiled` and the
input's filter in it. `table_sql` reads the view `table_rows`, which is the table in `table`. With `table_rows: last_run`, only
the rows that the last run wrote are in the view. A line with `split` also has `all_rows`, the same texts for one total. Use
them when a side has more than `max_groups` values. A difference up to `tolerance` is still the same.

Both kinds:
- Each result row has `group_value`. It is blank when there is one total for all rows. With `split`, blank is the group of
  the rows that have no value.
- Before two values are matched, capital letters and accents are taken away.
- A group that is only on one side counts as 0 on the other. A blank number counts as 0 too.
- Floating point totals are a little different each time. So the larger of 0.000001 and one part in 1,00,000 crore of the
  total is allowed.
- `params` has the type of each parameter. The `..._params` lists say where each one is in its text, as in `compiled`. A model
  gets the values of its last run.
- `digest` is made like the one of `compiled`. `notes` says what is left out, and why.
- The words are Same, Different, Behind and Not checked. Source moved is only for PRISM now: the block does not say which rows
  changed after the load. So a source that moved is Different, and a new load corrects it.
