# Spec: a small file loads quickly on Spark, and its log is easy to read

- Intent: `./intent.md` (approved 2026-12-22)
- Status: approved 2026-12-22
- Decisions: D184

## Design
- `prism/engine/spark_iceberg.py`
  - `frame_from_arrow` is the one way rows enter Spark: an Arrow table, one task for each 64 MB. Staging, the keys to
    close, model inputs and model outputs use it.
  - `_merge_scd2` counts rows, keys and versions in two queries and takes the skipped rows from sums. It writes nothing
    when there is no change, without asking Spark first.
  - `_current_snapshot` and `_ancestors` read the snapshots from the Iceberg table object.
  - `audit` asks for the total and the current rows in one query.
- `prism/core/json_source.py`: `_Records` counts what the left-out records have in place of the kind to load.
  `left_out_why` goes to the log line and to the run's result.
- `web/src/components/RunLog.tsx`: Spark's own lines show only when asked for. While a run goes on, the newest one shows.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (Spark) | the customer sample, two files | both load on Spark | no step starts a Python program, and staging gets one file for each table and load |
| A2 | test (Spark) | the same sample | the first file loads | Spark runs at most 120 stages for the four tables |
| A3 | test (Spark) | CSV files with repeated, unchanged and changed rows; change files sent twice; the JSON files | load on both engines | the same counts and the same tables |
| A4 | test (Spark) | rows over the size for one task, no rows, Spark 3.5 | they go to Spark | several tasks, an empty table, and the same rows |
| A5 | test | records of other kinds, long values and no value | load | the log and the result say which records load, and the most common kinds left out |
| A6 | test (web) | a log with Spark lines | open it; tick the box | they are hidden, then shown; warnings always show; no box without Spark lines |
| A7 | measure | a machine set to work as on Windows | the sample loads before and after | the times are written down in D184 |
| A8 | ui | the customer page | Run now on Spark, then open the log | PRISM's lines only, the reason for the 6 left-out records, and the box for the Spark lines |

## Tests to write first
- `tests/test_spark_engine.py`, `tests/test_json_source.py`, `web/src/components/runlog.test.tsx`,
  `web/src/pages/json.test.tsx`

## Standards check
- engines-and-providers, datalake-scd2, plain-language, thin-front-ends, decisions-log (D184), tests-and-verify.

## Risks and rollback
- The skipped rows are now a sum. The Spark tests compare them with the local engine for every kind of file.
- Rollback: revert the D184 commits; no table or config changes shape.
