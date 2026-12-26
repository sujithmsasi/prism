---
name: datalake-scd2
description: Use when changing loads, engines, specs or tests that touch the datalake layer. The datalake keeps SCD2 history by standard with configurable column names and etl_business_date on every row.
---
# The datalake is SCD2-managed by standard

Decisions: D56, D58, D59, D60, D61, D182, D205, D212. Code: `prism/engine/local_iceberg.py`, `prism/engine/spark_iceberg.py`,
`prism/core/standard_columns.py`, `prism/core/config.py`.

## Rule
- `datalake.history` is `scd2` by default (`append` only when a spec says so).
- SCD2 columns: `record_effective_date`, `record_expiration_date`, `latest_row_indicator` (`Y`/`N`).
  The open end is `9999-12-31`. Names, flag values and open end come from `scd2:` in config, never hard-coded.
- Every staging, datalake and base row carries `etl_business_date`, the run's business day (default: today, UTC).
- Merge on the null-safe business key (`key_hash`):
  - new key or changed `record_hash` -> new current version, the old one is closed (`N`);
  - row equal to the current version -> skipped, so reprocessing adds nothing;
  - delete (`op_type` D) -> current version closed;
  - full extract (`load_mode: full_file`) -> keys missing from the file are closed.
- Change files: a change at or below the sequence of the current version, or of the last delete, is skipped. The 1:1
  base table copies the current rows of the datalake (D205).
- The 1:1 base table remembers the save of the datalake that it followed, and takes what it missed (D215). With history it
  also closes the keys that the datalake closed (D214).
- Rows can wait in staging (D212). `waiting.current_rows_sql` gives a live mart the rows that the load will give. So a change
  to the merge rules changes that SQL too, and `tests/test_live_staging.py` compares the two.
- Closing a version changes its end date and flag only. Values of columns the spec no longer has stay (D182).
- The effective date comes from arrival time, the business date, a column or the file name (`datalake.effective_date`).

## Do
- Read column names through `settings.scd2("<logical name>")` and `settings.scd2_flags`, in both engines.
- Test with at least: one new key, one change, one unchanged repeat, one delete, one full-extract removal.
- Check exactly one current row per key and no overlapping date ranges.

## Do not
- Use the old names `effective_from`, `effective_to`, `is_current` in new code (old tables are migrated once).
- Hard-code `Y`, `N` or `9999-12-31` outside config defaults.
- Change SCD2 behaviour in one engine only: local and Spark must agree.
