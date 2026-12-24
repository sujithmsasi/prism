# Run control, CDC and data controls on the Spark runner

Status: design proposal for review. Decision records: D58 to D63 in `docs/decisions.md`. Part of it is built in the local engine already (see "What is built now"); the rest describes the production Spark runner.

## The short answer: our own metadata-driven runner, not Spark Declarative Pipelines

`docs/production-path.md` (D47) recommends one generic Spark runner that reads the active spec at run time. This document confirms that choice and fills in what the runner does for each object.

We write our own small framework: one PySpark entry point with a fixed set of **load patterns** (append, full snapshot, incremental, SCD1, SCD2, CDC apply, transaction dedupe), each implemented once with Iceberg `MERGE INTO`. The spec picks the pattern; the runner never changes per object.

Why not Spark 4.1 Declarative Pipelines (SDP):

| | Spark 4.1 SDP | Our runner with load patterns |
| --- | --- | --- |
| What it models | Datasets (streaming tables, materialized views) and the flows between them | Exactly our layers: landing, staging, datalake, base, with the platform's SCD2 and controls |
| CDC apply and SCD2 | Not in open-source Spark 4.1 (the AUTO CDC flows are a Databricks feature; check again at build time) | The CDC apply and SCD2 MERGE described below, with our column names |
| Run control, business date, reruns, backfill | Not modelled; the pipeline owns its own state | Our run control tables (below), visible in the UI |
| Spark version | Needs Spark 4.1 | Plain DataFrames and `MERGE INTO` run on Spark 3.5 and 4.x, so AWS Glue works today and EMR Serverless when we want a newer Spark |
| Controls that fail the pipeline | Expectations per dataset | Load assurance, reconciliation, integrity and custom SQL controls per layer, with severity |
| Debugging | A dataflow graph the engine plans | One readable function per pattern, tested once against every spec |

SDP stays an option for a single piece later (for example a streaming append from Kafka into staging), behind the same `Engine` protocol. The spec does not change either way (CLAUDE.md engine rule).

## Load patterns

| Pattern | Spec | What the runner does |
| --- | --- | --- |
| Append | `datalake.history: append` | Every landed row is written; nothing is merged |
| Full snapshot | `load_mode: full_file` (files) or `extract: full` (JDBC) | SCD2 MERGE of the whole snapshot; keys missing from the snapshot are closed (D60) |
| Incremental | `extract: incremental` + `watermark_column` | Extract rows changed since the last watermark, then SCD2 MERGE; deletes are not seen |
| CDC apply | `connector: cdc` + `op_column`, `sequence_column` | Changes applied in sequence order; every change becomes a version; deletes close the key (D61) |
| SCD1 | `base.history: scd1` | Upsert on the key, remove a key whose last change is a delete |
| SCD2 | `datalake.history: scd2` (standard), `base.history: scd2` | New version per changed row, previous one closed |
| Transaction dedupe | key + `dedupe: exact_duplicates` | Rows equal to what is already there are skipped, so a re-sent file adds nothing |

## etl_business_date

Every run has one **business date**: the day the data belongs to, which is not always the day it was loaded (a Monday run loads Friday's settlement, a backfill loads last month).

- It comes from the run control (the scheduler passes it; Run now defaults to today in UTC; the API takes `business_date`).
- It is written on every row of staging, datalake and base as `etl_business_date` (a landing column, so its name comes from config like the others).
- It can be the SCD2 effective date (`datalake.effective_date: business_date`), which is what the APS full extracts use.
- An earlier business date than the last loaded one is a **backfill** (see "Reruns and backfill").

## SCD2: the platform's column names

The datalake keeps SCD2 history by standard (D56); base can too. The column names and flag values come from `config.yaml` (D58), defaulting to the organisation's standard:

| Logical | Column | Value |
| --- | --- | --- |
| effective from | `record_effective_date` | when this version became valid (UTC timestamp) |
| effective to | `record_expiration_date` | when it stopped being valid; the open-end date `9999-12-31` while it is current |
| current flag | `latest_row_indicator` | `Y` for the current version, `N` otherwise |

```yaml
scd2:
  columns: {effective_from: record_effective_date, effective_to: record_expiration_date, is_current: latest_row_indicator}
  flags: {current: "Y", expired: "N"}
  open_end: "9999-12-31T00:00:00+00:00"   # null leaves record_expiration_date empty on current rows
```

Rules:

- A new key or a changed record hash becomes a new version (`Y`, open end) and closes the current one: its `record_expiration_date` becomes the new version's `record_effective_date` and its indicator `N`.
- A row equal to the current version is skipped, so reprocessing adds nothing.
- **Delete (tombstone).** A CDC delete, or a key missing from a full snapshot, closes the current version at the delete time. A CDC delete also writes the delete row itself as a closed version (`op_type` D, `N`, effective = expiration = delete time): the tombstone, so the history shows when and how the key went away. A deleted key has no `Y` row.
- The record hash covers business values only. For CDC the tool's header columns are left out, so an update that changes nothing the business sees adds no version.

### Where record_effective_date comes from (D59)

`datalake.effective_date` picks the source, per object:

| Value | record_effective_date is | Typical use |
| --- | --- | --- |
| left out (`arrival`) | the time the batch arrived | files with no business time |
| `business_date` | the run's `etl_business_date` at 00:00 UTC | daily full extracts (APS) |
| `column` + `effective_date_column` | a date or timestamp column in the data | CDC (`header__timestamp`), or a source `valid_from` |
| `file_name` + `effective_date_pattern` (+ `effective_date_format`) | a date in the file name, for example `_(\d{8})\.csv$` | daily files named by date |

Late data: when a version arrives with an effective date earlier than the current one, today's engine still closes the current version at the new date. The runner should detect this (effective date before the current version's) and either reject it as a control failure or insert the version into the right place in the history. Recommendation: reject in the first release and handle it through backfill (below).

## Qlik Replicate CDC (D61)

Qlik Replicate writes change tables (`<table>__ct`) or change files with header columns before the table's own columns. From the Qlik Replicate documentation (Change Tables, May 2026), with the default `header__` prefix:

| Column | Meaning |
| --- | --- |
| `header__change_seq` | `YYYYMMDDHHmmSShh` + 19-digit change number (35 characters); increases monotonically across the task |
| `header__change_oper` | `I`, `U`, `D`, or `B` for a before-image |
| `header__change_mask` | bit mask of the changed columns |
| `header__stream_position` | position in the source log (SCN, LSN) |
| `header__operation` | `INSERT`, `UPDATE`, `DELETE` or `BEFOREIMAGE` |
| `header__transaction_id` | source transaction id (hex) |
| `header__timestamp` | original change time, documented as UTC and possibly approximate |
| `header__partition_name` | only with change data partitioning |

Points that matter for apply:

- **Order by `header__change_seq`**, not by timestamp: the timestamp can repeat or be approximate; the change number always increases.
- **Before-images** carry the same change number as their update. They are skipped (the update row has the after values).
- **Idempotent**: the datalake keeps each version's `header__change_seq`; a change at or below the sequence of the current version, or of the last delete, is skipped (D205), so reprocessing a file, or overlapping files, adds nothing.
- **Every change is a version**: two updates to the same key in one file become two versions, each valid until the next one's `header__timestamp`. Base (SCD1) takes the last change.
- **Time zone**: the Expression Builder page of the same documentation calls the related `AR_H_TIMESTAMP` "local time on the Replicate server". Confirm on the first real file whether `header__timestamp` is UTC; if not, set `time_zone_from` or a fixed zone on that column.
- The prefix is configurable in Qlik (task settings > metadata), so it is `source.header_prefix` in the spec.

The FIN `payment_in_transit` spec shows the mapping:

```yaml
source:
  system: fin
  connector: cdc
  op_column: header__operation
  op_values: {insert: INSERT, update: UPDATE, delete: DELETE, before_image: BEFOREIMAGE}
  sequence_column: header__change_seq
  timestamp_column: header__timestamp
  header_prefix: header__
datalake:
  history: scd2
  effective_date: column
  effective_date_column: header__timestamp
```

On Spark the apply is one MERGE per batch: read the new staging rows, drop before-images, drop rows at or below the current sequence per key (a join to the current versions, and to the last delete of keys that have none), number the remaining changes per key by sequence with a window, build each version's expiration from the next change's effective date (`lead()`), then `MERGE INTO` closes the current version of every touched key and inserts the new versions.

## Incremental reads by Iceberg snapshot id

The existing Qlik CDC framework already in use reads staging incrementally by Iceberg snapshot id and stores the last processed one. That is faster than filtering the table, and it becomes the **standard hop from staging to datalake for every source**, not only CDC:

1. Staging is append-only in the runner (each batch is an `append` snapshot). The local prototype overwrites staging per batch; that changes with the Spark engine.
2. The datalake step reads only the new snapshots:

   ```python
   spark.read.format("iceberg") \
       .option("start-snapshot-id", state.last_snapshot_id) \
       .option("end-snapshot-id", staging.current_snapshot_id) \
       .load("staging.fin_fin_payment_in_transit")
   ```

3. After the datalake MERGE commits, the runner records `end-snapshot-id` as `last_snapshot_id` for that hop. If the MERGE fails, the state is not advanced, so the next run reads the same snapshots again; with the idempotent MERGE above that is safe.

Caveats to design for:

- Incremental reads cover `append` snapshots only. Compaction (`rewrite_data_files`) creates `replace` snapshots, which are skipped, which is what we want. A delete or overwrite on staging must not happen (staging retention is done by expiring snapshots, not by deleting rows).
- Snapshot expiry on staging must keep every snapshot newer than the slowest consumer's `last_snapshot_id`. The runner checks this before reading and fails with a clear message if the snapshot is gone (then a full re-read of staging for that business date is the fallback).
- Datalake to base cannot use the same trick, because the datalake is MERGEd (it has `overwrite` snapshots). Iceberg's changelog view (`create_changelog_view`) does not work either: it stops with an error on merge-on-read tables. The base copy of an object filters on the batch ids the run produced. Other readers use the table's change list (D187, `docs/change-list.md`).

## Run control tables

Brainstorm on the questions raised, with a recommendation for each.

### How a table is identified: etl_task_id or the spec's names?

A numeric `etl_task_id` that people allocate and keep in a spreadsheet is the traditional pattern, and its pain is real: ids get reused, environments drift, and nobody can read a log line. But an id that never changes is still useful, because names do change (D45 rename, D57 system rename).

Recommendation: both, with different jobs.

- `object_key` = `domain.system.object` (for example `finance_accounting.fin.payment_in_transit`): what people see, what the UI and logs show, what the spec already holds.
- `object_id`: a generated, never reused id (a UUID or ULID) assigned by the registry when the object is first published, stored in the registry, never typed by anyone. Run history, watermarks and audits join on `object_id`, so a rename only updates the registry row.

That keeps the benefit of a task id without hand-managed numbers. If an existing scheduler or monitoring tool needs a numeric id, the registry can also hand out a sequence number as an alias.

### The tables

All live in the metadata database (`docs/plan.md`: Postgres on RDS, or DynamoDB per D47's open decision), not in Iceberg, because they are small, updated row by row and read by the UI.

**object_registry**: one row per object and environment.

| Column | Example |
| --- | --- |
| object_id | 01JDX3… |
| object_key | finance_accounting.fin.payment_in_transit |
| active_spec_version | 4 |
| load_pattern | cdc_apply |
| schedule | `cron(0 6 * * ? *)` or `on_file` |
| enabled | true |

**run_control**: one row per run.

| Column | Notes |
| --- | --- |
| run_id | generated |
| object_id | |
| etl_business_date | the date the run loads |
| run_type | `scheduled`, `manual`, `rerun`, `reprocess`, `backfill` |
| attempt | 1, 2… for retries of the same business date |
| status | `running`, `succeeded`, `failed`, `stopped_*` (as today), `skipped` |
| spec_version, runner_version | what loaded it |
| started_at, finished_at | |
| batch_ids | the batches the run wrote |
| error | message when failed |

**load_state** (watermarks): one row per object and hop.

| Column | Notes |
| --- | --- |
| object_id, hop | `source_to_landing`, `staging_to_datalake`, `datalake_to_base` |
| extract_mode | `full` or `incremental` |
| watermark_column | for example `updated_ts` (JDBC incremental) |
| last_watermark_value | the highest value loaded, as text plus its type |
| last_snapshot_id | Iceberg snapshot id processed (staging to datalake) |
| last_business_date | the latest business date loaded |
| updated_at, run_id | which run advanced it |

A JDBC full extract has no watermark; an incremental one stores `last_watermark_value` (today the local engine keeps it in `warehouse/_prism/jdbc_state.json`). CDC stores the last `header__change_seq` too, so a gap or an out-of-order file is visible.

**staging_waiting**: one row per batch that passed its staging tests and waits for the datalake load (D212). The row goes when the batch is loaded, or when a check stops it.

| Column | Notes |
| --- | --- |
| place | the order in which the batches came |
| object_id, engine, batch_id | whose rows they are, and on which engine |
| file, file_hash, rows, etl_business_date, staged_at | what the load needs later |
| snapshot_id | the staging save with its rows (Spark) |
| watermark | where the next extract starts once the batch is loaded (databases) |
| tries | how often a load of it started, so that a second try adds nothing twice |

**table_audit**: one row per table, layer and business date (the daily counts).

| Column | Notes |
| --- | --- |
| object_id, layer, etl_business_date, run_id | |
| rows_in | rows the batch brought |
| inserted, updated, deleted, unchanged | from the MERGE |
| total_rows, current_rows | after the run (`current_rows` = `latest_row_indicator` Y) |
| snapshot_id | the Iceberg snapshot the run committed |

Are insert, update and soft-delete counts worth keeping? Yes. They cost nothing (the MERGE returns them and Iceberg's snapshot summary has added and deleted records), and they are the signal for most real incidents: a full extract that suddenly closes 40% of keys, a CDC feed that stops sending updates, a day with zero inserts. They also feed anomaly checks (below). Keep them per layer and day; it is a few hundred rows a day for the whole platform.

**control_result**: one row per control per run (see "Layer controls").

### Reruns and backfill

- **Rerun** (same business date, after a failure): runs again from the last good state. Because every MERGE is idempotent (record hash, change sequence, file hash), a rerun never duplicates.
- **Reprocess** (same file, new spec version, D44): as today, forced through the file-hash check.
- **Backfill** (an earlier business date): for SCD2 this is late data. First release: allowed only when no later business date has loaded for that object, or as a **replay**: rebuild the object's datalake from that business date forward by re-applying the staging snapshots in order (staging is append-only, so it holds them). The UI shows backfill as its own run type and asks for confirmation, because it rewrites history.

## Layer controls

Controls are checks with a severity. `fail` stops the pipeline (the run fails, downstream runs do not start, notifications go out); `warn` records and notifies. Today's tests and reconciliation (D21, D30) become the first controls; the spec gains a `controls` block per layer.

### Datalake: load assurance

Did we load everything the source sent?

- **Row count against the source**: JDBC counts `SELECT COUNT(*)` with the same filter at extract time; the extracted file must match.
- **Trailer or control file**: many file feeds send a trailer row or a `.ctl` file with the row count and a hash total (for example the sum of amounts). The connector reads it and the control compares.
- **Staging = datalake split**: rows in = new + changed + unchanged (+ skipped before-images), already checked today.

```yaml
controls:
  datalake:
    - {name: rows_match_source, type: load_assurance, source: jdbc_count, severity: fail}
    - {name: trailer_count, type: load_assurance, source: trailer, trailer_row: last, count_field: 2, severity: fail}
    - {name: amount_hash_total, type: load_assurance, source: trailer, sum_column: amount, total_field: 3, severity: fail}
```

### Base: reconciliation and integrity

- **Datalake vs base**: current datalake rows (`latest_row_indicator` Y) equal base rows for SCD1; per business date for SCD2.
- **One latest row per key**: `SELECT key, COUNT(*) FROM t WHERE latest_row_indicator = 'Y' GROUP BY key HAVING COUNT(*) > 1` returns nothing.
- **No overlapping or gapped windows**: each version's `record_expiration_date` equals the next version's `record_effective_date`.
- **Referential**: a column's values exist in another object's current rows (for example `pan_id` in `paninfo`).

```yaml
controls:
  base:
    - {name: datalake_matches_base, type: reconciliation, severity: fail}
    - {name: one_latest_row_per_key, type: integrity, check: single_current, severity: fail}
    - {name: windows_continuous, type: integrity, check: scd2_windows, severity: warn}
    - {name: card_exists, type: integrity, check: foreign_key, column: pan_id, references: paninfo.pan_id, severity: warn}
```

### Master (models): custom SQL controls

Model specs (D50) get the same block, with `type: sql`: a query that returns the failing rows (empty = pass), or a single value compared with a threshold.

```yaml
controls:
  - name: every_base_latest_in_master
    type: sql
    severity: fail
    sql: |
      SELECT b.transaction_id FROM base.card_transaction b
      LEFT JOIN master.card_transaction_golden m USING (transaction_id)
      WHERE m.transaction_id IS NULL
  - name: daily_amount_within_rolling_average
    type: sql
    severity: warn
    returns: value
    threshold: {max: 0.3}
    sql: |
      WITH d AS (SELECT etl_business_date, SUM(signed_amount) AS amt FROM master.card_transaction_golden GROUP BY 1)
      SELECT ABS(amt / AVG(amt) OVER (ORDER BY etl_business_date ROWS BETWEEN 7 PRECEDING AND 1 PRECEDING) - 1)
      FROM d ORDER BY etl_business_date DESC LIMIT 1
```

The SQL runs in the engine (DuckDB locally, Spark in production) with the same guard as model SQL today: one SELECT, no file access. Business rules that already exist on objects and models (`tests.business`) stay; `controls` is for checks across rows, tables or days.

## Notifications in the spec

Each object and model spec says who hears about what. Addresses are not written in the spec (it is copied between organisations and environments); the spec names a channel and `config.yaml` maps channels to addresses per environment.

```yaml
notifications:
  - {on: [failed, control_failed], channel: finance_data_oncall}
  - {on: [schema_change], channel: finance_data_stewards}
  - {on: [succeeded], channel: finance_daily_digest, digest: daily}
```

```yaml
# config.yaml (gitignored), per environment
notification_channels:
  finance_data_oncall: {email: ["<distribution list>"]}
  finance_data_stewards: {email: ["<distribution list>"], teams_webhook_env: PRISM_TEAMS_FINANCE}
```

Delivery: the Step Functions failure branch publishes to SNS (or SES for formatted email); the message carries the object, business date, status, the failing controls and a link to the run in the UI. The domain spec can set defaults that objects inherit.

## How it maps to the Spark runner

| Concern | Runner step | Where it lives |
| --- | --- | --- |
| Which objects, which spec | read `object_registry` and the active spec | metadata DB + spec registry (D47) |
| Business date | from the Step Functions input; default today | `run_control.etl_business_date` |
| Source to landing | connector: copy file / JDBC extract (full or since watermark) / CDC files | `load_state` hop `source_to_landing` |
| Landing to staging | type with the spec, add landing columns incl. `etl_business_date`, append | Iceberg `staging.<table>` |
| Staging to datalake | incremental read by snapshot id, load pattern MERGE, SCD2 columns | `load_state.last_snapshot_id` |
| Datalake to base | batch ids of this run (later: changelog view), SCD1/SCD2 MERGE | `run_control.batch_ids` |
| Controls | after each layer; `fail` stops the run | `control_result` |
| Counts | MERGE metrics + snapshot summary | `table_audit` |
| Notifications | Step Functions branch to SNS/SES | spec `notifications` + config channels |
| Models (base/master) | DuckDB locally; Spark SQL in production | model specs (D50) |

```text
Step Functions (one execution per object and business date)
  start run (run_control: running)
  → extract / land             (connector)
  → staging append             (snapshot S)
  → datalake MERGE             (reads snapshots after last_snapshot_id .. S; SCD2 / CDC apply)
  → datalake controls          (load assurance)        ── fail → notify, run failed
  → base MERGE                 (batch ids of this run)
  → base controls              (recon, integrity)      ── fail → notify, run failed
  → write load_state, table_audit, run_control: succeeded
  → trigger dependent models   (master controls; fail → notify)
```

## What is built now (local engine, this change)

- `etl_business_date` on every staging, datalake and base row; Run now and the API take a business date; runs record it (D58).
- SCD2 columns `record_effective_date`, `record_expiration_date` (open end `9999-12-31`) and `latest_row_indicator` Y/N, names and values from config; tables written with the earlier names are renamed once on first use (D58).
- `datalake.effective_date`: arrival, business date, column or file name (D59), with an editor field.
- Full snapshots close keys missing from the file or extract (D60).
- Qlik CDC apply as above, with synthetic Qlik change files, and CDC objects can run (D61).
- Seed: APS (JDBC, full extract daily: `onetimetransaction`, `paninfo`) and FIN (Qlik CDC: `payment_in_transit`) replace the generic JDBC and CDC examples (D60, D61).
- The object page Data tab shows staging and datalake only (D62).

Built with the Spark engine (D64): the run control, load state, audit and control result tables (SQLite in `warehouse/_prism/run_control.db`, written by both engines), append-only staging with incremental snapshot reads, the datalake and base MERGEs, and built-in controls after each layer (one latest row per key stops the run). See `docs/spark-local-setup.md`.

Not built: `controls` and `notifications` in the spec (the controls are built in for now), backfill replay, late-arriving versions.

## Other ideas for an enterprise product

- **Data observability on the audit counts**: alert when today's inserts, updates or closes are far from the usual range for that object and weekday, without anyone writing a control.
- **Freshness SLAs** per `freshness_tier`: a missing file or a late CDC feed raises an alert before the business notices.
- **Column classification and masking**: tag PII and card data in the spec (`classification: pii`), apply Lake Formation tags or column masks automatically, and refuse onboarding a column that looks like a card number in clear.
- **Right to erasure on SCD2**: a governed purge that removes a key from every version and snapshot (Iceberg `rewrite` plus snapshot expiry), with an audit record.
- **Lineage** (OpenLineage events from the runner): from a landing file to every model that used it, and impact analysis before a breaking spec change.
- **Iceberg table maintenance** as a platform job: compaction, snapshot expiry (respecting the incremental readers' state), orphan file clean-up, with cost per table.
- **Cost attribution** per object and domain (Glue DPU-seconds from the run control), shown on the domain page.
- **Replay and backfill from the UI** with a preview of what would change, and an approval step.
- **Data contracts**: the published spec becomes the contract with the source team; a schema change at the source opens a review automatically (the schema-change flow, D21, extended to the source owner).
- **Approval audit trail and four-eyes rule** for breaking changes and production promotion, exportable for audit.
- **Quality scorecard** per domain: share of objects with passing controls, freshness met, owners and descriptions filled in.
- **Integrations**: Teams or Slack alerts, ServiceNow or Jira tickets for failed controls, a catalog (DataZone or another) fed from the specs.
