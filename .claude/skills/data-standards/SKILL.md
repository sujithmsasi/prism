---
name: data-standards
description: Use when adding columns, tables, types or landing logic. Iceberg merge-on-read, landing columns named from config, snake_case, decimal amounts, UTC timestamps.
---
# Data standards

Source: CLAUDE.md "Data standards", D58, D182. Code: `prism/core/standard_columns.py`, `prism/core/config.py`, `prism/core/types.py`, `prism/connectors/file_csv/connector.py`.

## Rule
- Tables are Iceberg, merge-on-read. Names: `<layer>.<domain prefix>_<system>_<object>`.
- Layers: landing (files) -> staging -> datalake -> base -> master -> mart (mart on the model spec, D132).
- Landing columns on every staged row: `batch_id`, `load_timestamp`, `record_hash`, `op_type`, `schema_version`,
  `source_file`, plus `etl_business_date`. Their names come from `landing_columns` in config.
- Every column PRISM adds is in one list, `standard_columns.COLUMNS`, with its type, layers and place. Both engines
  build tables from it. The names can be changed on Settings > Standards; tables follow at their next load.
- Staging holds every column of the spec. A column with `staging_only: true` does not reach the datalake or base and is
  not in the record hash. Use `spec.in_datalake()` wherever the datalake or base columns are meant.
- Base audit columns: `created_ts`, `updated_ts`. SCD2 columns: see the datalake-scd2 skill.
- Column names snake_case, no units or brackets, no reserved words.
- Amounts are `decimal(p,s)`, never float. Timestamps are stored in UTC.
- A schema change (new, missing or retyped column) stops the load and records a schema event by default.

## Do
- Add a new system column to `standard_columns.COLUMNS` and nowhere else.
- Read every system column name from settings; test with a config that renames them.
- Keep the null-safe business key (D18) when a key column can be null.

## Do not
- Hard-code a landing or SCD2 column name in engine or connector code.
- Store local times or floats for money.
