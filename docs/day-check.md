# End of day check

Decision: D203. Code: `prism/core/day_check.py`, `prism/connectors/jdbc/extract.py`, `web/src/pages/DayCheckPage.tsx`,
`web/src/components/DayCheck.tsx`.

Once a day, a person sees for each table whether the datalake has the same numbers as the source. Today the check covers
the step from the source to the datalake. Base, master and mart come next.

## What it compares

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

## The words

| Word | Meaning | What to do |
|---|---|---|
| **Same** | Rows and totals agree | Nothing |
| **Different** | They do not agree, or the last file or extract of the day did not load | Open the table, and look at the numbers and keys |
| **Source moved** | Rows changed in the source after the last load, and they are the only difference | Load again, then check |
| **Not checked** | The reason is next to the table | See the reason |
| **Behind** | An input has newer data than the table. This comes with the models | Run the model, then check |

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
- `python -m prism day-check <domain> [--date 2026-12-23] [--table <object>] [--format text|csv|json] [--out <file>]`.
  It ends with 1 when a table is Different, and with 2 when it could not start. Without a date it uses today (UTC).
- `POST /api/domains/{domain}/day-check` with `business_date` and `tables`, and `GET` of the same path with `date`.
- Export: `GET /api/domains/{domain}/day-check/export?format=csv|json`, contract `prism-day-check/v1`.

## Limits

- A check asks the source for a count and the named totals. On a big table this can read the whole table. Leave out a busy
  source with `day_check.skip_sources` in `config.yaml`.
- Landed files with more than 10 lakh rows in total are not read again. Keys are compared one by one up to the same number.
- LUMEN does not run the check yet. A spec with `day_check` can be published, with a note: an older LUMEN release can
  refuse a field it does not know.
- `python -m prism` checks the local tables. The check of tables in AWS is a later step.
