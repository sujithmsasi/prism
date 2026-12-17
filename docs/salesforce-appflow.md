# Salesforce through Amazon AppFlow (D112)

Built. A Salesforce object with `api: appflow` is copied to the landing bucket by an Amazon AppFlow flow that PRISM generates into the object's stack, and LUMEN loads what the flow writes, like files, with D97's split (Lambda staging, Glue datalake for heavy runs). The rule stays the same as D107's: **PRISM authors, tests and publishes; LUMEN runs; AppFlow's own schedule (or Control-M for on-demand flows) starts the copy; IRIS gates every deployment.**

AppFlow sits beside the Bulk API and Pub/Sub API (`docs/salesforce-ingestion.md`). Pick it when the AWS account should own the Salesforce copy with no code to run for the extract: AppFlow pages the Bulk API, retries and writes S3 by itself. The Bulk API adapter stays the default for objects that need window control, sliced first pulls or `key_compare` on every run.

## What AppFlow does (checked 2026-12-09)

| Question | Answer | What PRISM does with it |
| --- | --- | --- |
| Incremental transfer | Only on schedule-triggered flows. The first scheduled run reads the last 30 days of the chosen time field; later runs read from the previous run's end | `extract: incremental` needs `trigger: scheduled`. A one-off on-demand **initial flow** (full) is generated for history unless `initial_load: last_30_days` is chosen |
| Which time field | A timestamp field of the object (`SystemModstamp`, `LastModifiedDate`, ...) | The spec's watermark column's Salesforce field |
| Schedule format | `rate(<n>minutes|hours|days)` or a cron expression; Salesforce flows run at most once a minute; `ScheduleOffset` delays each run by up to 36,000 seconds | `appflow.schedule` is validated and normalised (`rate(1 hour)` becomes `rate(1hours)`); `schedule_offset_minutes` 0 to 599 |
| Status after create | A scheduled flow is created as Draft unless `FlowStatus` says Active; an on-demand flow is Active by default | Generated scheduled flows set `FlowStatus: Active`; on-demand flows leave it out |
| Salesforce API | `AUTOMATIC` switches between REST and Bulk API 2.0 at 1,000,000 records, and the two format dates and empty values differently | The API is pinned: `bulkv2` (default) or `rest` for small objects; never automatic |
| Compound fields | Bulk API 2.0 does not return compound address or geolocation fields | Drafts from the describe already leave them out (D110) |
| Deleted records | `IncludeDeletedRecords` returns deleted rows with `IsDeleted = true` while they are in the Recycle Bin (15 days at most) | `deletes: query_all` turns it on; a row with `IsDeleted` true loads as a delete (a tombstone, `op_type` D) |
| Hard deletes | Rows deleted for good never come back | `query_all` objects get a weekly Id-only **keys flow**, `key_compare` objects a daily one; the key snapshot closes the missing keys, refused when it would close more than 5% |
| Output layout | `<bucket>/<prefix>/<flow name>/<yyyy>/<mm>/<dd>/<execution id>/<files>` with `PrefixConfig` `PATH`, `DAY`, `EXECUTION_ID`; aggregation into files of a target size | `PrefixType: PATH`, `PrefixFormat: DAY`, `PathPrefixHierarchy: [EXECUTION_ID]`, `AggregationType: None` with `TargetFileSize: 128` MB, CSV or Parquet (`PreserveSourceDataTyping` for Parquet) |
| Knowing a run finished | AppFlow sends `AppFlow End Flow Run Report` events to EventBridge (`source: aws.appflow`), with `flow-name`, `execution-id` and status; `DescribeFlowExecutionRecords` lists runs with `executionStatus`, `dataPullStartTime`, `dataPullEndTime` and records processed | An EventBridge rule on the flow names starts the load; no S3 file-arrival rule |
| Filters | Filter tasks run in Salesforce before transfer; date and time values are epoch milliseconds, `BETWEEN` takes `LOWER_BOUND` and `UPPER_BOUND` | `appflow.filters` on spec columns, rendered as AppFlow tasks |
| Bucket access | The destination bucket's policy must let `appflow.amazonaws.com` put objects; scope it with `aws:SourceAccount` and `aws:SourceArn` | Shared infrastructure, named in the publish notes, not in each object's stack |
| Connection | A Salesforce connector profile (OAuth through AppFlow's own Salesforce app, or the organisation's own connected app) is created once per account | The repository link names it per system (`appflow_connections`); templates never hold the OAuth tokens |
| Limits | Per account and region: 1,000 flows, 100 connector profiles; a Salesforce run up to about 15 GB and 48 hours | One flow per object, plus the initial and keys flows when they apply |

Sources are listed at the end.

## The spec

```yaml
# specs/<domain>/crm/opportunity.yaml (source block)
source:
  system: crm
  connector: salesforce
  api: appflow
  sobject: Opportunity
  extract: incremental          # incremental needs trigger: scheduled
  watermark_column: system_modstamp
  deletes: query_all            # query_all | key_compare | none (bulk_api and appflow)
  appflow:
    flow: generated             # generated | existing (a flow the Salesforce team already runs)
    trigger: scheduled          # scheduled | on_demand (Control-M starts it; full extracts only)
    schedule: rate(1days)
    schedule_offset_minutes: 0
    data_transfer_api: bulkv2   # bulkv2 | rest
    file_type: csv              # csv | parquet
    initial_load: full_flow     # full_flow | last_30_days
    initial_from: null          # optional YYYY-MM-DD lower bound for the initial flow
    filters: []                 # [{column, operator, value, value_to}]
    landing_prefix: null        # default appflow/<domain>/<system>/<object>
    deactivate_after_failures: null
```

Rules the spec enforces: the `appflow` block only on `api: appflow`; `deletes: query_all` needs a column whose source is `IsDeleted`; `flow_name` at most 200 characters (AppFlow allows 256, leaving room for the environment prefix and `-initial` or `-keys`); an existing flow needs `flow_name` and `landing_prefix`; a generated scheduled flow needs `schedule`; an on-demand flow has none and cannot be incremental; filter columns must be spec columns; `between` needs `value_to`. Import from the describe (Connection and objects, "Import with AppFlow") and the onboarding wizard both draft a generated daily flow.

## What publish generates

For a generated flow, the object's CloudFormation stack holds:

- `Flow`: the main flow (`${Environment}-prism-<domain>-<system>-<object>` unless `flow_name` is set). Source Salesforce through the system's connector profile, pinned API, `IncludeDeletedRecords` for `query_all`, `EnableDynamicFieldUpdate: false` (new Salesforce fields reach the datalake through a spec change, D56). Tasks: one projection filter of the spec's fields, one `Map` per field, then the filters. Incremental flows set `IncrementalPullConfig.DatetimeTypeFieldName`.
- `InitialFlow` (incremental objects with `initial_load: full_flow`): the same fields, on demand, full, with `initial_from` as a filter when set.
- `KeysFlow` (`deletes: query_all` or `key_compare`): `Id` only, full, scheduled `rate(7days)` or `rate(1days)`.
- The D97 split load (staging Lambda on LUMEN's image, datalake Glue job), with `FlowRunRule`, an EventBridge rule on `aws.appflow` / `AppFlow End Flow Run Report` for this object's flow names, targeting the Lambda.

Every flow is conditional on the `LandingBucket` parameter: with it empty the stack creates no flow, and the domain repository's PR check fails `PRISM-DEPLOY-02` (`appflow_landing_bucket`). An existing flow gets only the load and the rule. Publish is blocked without an AppFlow connection for the system on the repository link, and for any engine other than `appflow` (there is no fallback adapter). The job config gains an `appflow` section and a split trigger `appflow_run` in place of the file-arrival trigger:

```json
"appflow": {
  "flow": "generated",
  "flow_name": "${Environment}-prism-finance-accounting-crm-opportunity",
  "sobject": "Opportunity",
  "extract": "incremental",
  "landing": {"bucket_parameter": "LandingBucket", "prefix": "appflow/finance_accounting/crm/opportunity",
              "layout": "<prefix>/<flow name>/<yyyy>/<mm>/<dd>/<execution id>/<file>", "file_type": "csv"},
  "load": {"unit": "execution", "order": "data_pull_end_time", "status": "Successful",
           "verify_records": true, "on_flow_run": "AppFlow End Flow Run Report"},
  "connector_profile": "${Environment}-crm",
  "trigger": "scheduled", "schedule": "rate(1days)", "data_pull_mode": "Incremental",
  "watermark_field": "SystemModstamp", "data_transfer_api": "BULKV2",
  "fields": ["Id", "IsDeleted", "AccountId", "Name", "StageName", "..."],
  "include_deleted_records": true, "filter_tasks": [],
  "initial": {"flow_name": "...-initial", "from": null, "from_epoch_ms": null, "load_before": "..."},
  "key_compare": {"flow_name": "...-keys", "schedule": "rate(7days)", "max_close_pct": 5},
  "orchestration": "appflow_schedule"
}
```

`orchestration` is `controlm` for generated on-demand flows: Control-M starts them through `lumen-launch` with `target = appflow` (start the flow, poll the execution, exit 0 on `Successful`).

## How a run loads

1. AppFlow finishes a run and sends `AppFlow End Flow Run Report`. The rule invokes the staging Lambda (a catch-up every 30 minutes covers missed events).
2. LUMEN lists the flow's executions with `DescribeFlowExecutionRecords`, takes the `Successful` ones not yet loaded, oldest `dataPullEndTime` first, and loads each execution folder as one batch. Before the first main-flow execution it loads the initial flow's execution (`initial.load_before`), so history never lands after newer changes.
3. Each batch checks the files' row count against the execution's records processed, then runs staging and the datalake as D97 does (Glue above the split limits). The datalake merges on `Id` and skips rows whose hash is unchanged; `SystemModstamp` and `LastModifiedDate` are left out of the hash so a touch with no field change is skipped.
4. A row with `IsDeleted = true` (`query_all` only) closes the key's current version. A keys flow execution lists every current `Id`; current keys missing from it are closed, unless more than 5% of current keys are missing (Ids created since the last load do not offset missing ones), when the batch stops with `stopped_tests_failed` for a person to look at.
5. Salesforce timestamps (`2026-12-01T08:00:00.000Z`, `.000+0000`) parse as UTC.

D107's "an older effective time never replaces a newer version" rule is not added to the engines: executions load one at a time in data-pull order, so a later batch is never older than an earlier one.

## Without AWS

Run now on an AppFlow object writes simulated AppFlow output into `landing/<prefix>/<flow>/<yyyy>/<mm>/<dd>/<execution id>/` (same layout, CSV or Parquet, AppFlow's value formats, deterministic execution ids) and loads it: an initial run of forty records, a second run with changes, two new records, one `IsDeleted` row and one touched row, and a keys snapshot with one record deleted for good. Full objects get two full runs, the second missing records. "AppFlow output already in landing" loads every execution already there, oldest first. The demo and the tests need no AWS account.

## What LUMEN needs (planned for 0.5.0, with the Bulk adapter)

1. The `appflow` adapter in the Lambda image: on the `appflow_run` trigger or catch-up, list executions with `appflow:DescribeFlowExecutionRecords`, load each `Successful` execution once in `dataPullEndTime` order (initial flow first), check record counts, and hand each batch to the split's staging and datalake steps.
2. Read CSV and Parquet AppFlow output; parse Salesforce timestamps; `IsDeleted` true as a delete when `include_deleted_records`; leave `SystemModstamp` and `LastModifiedDate` out of the record hash.
3. The keys execution as a key snapshot with the `max_close_pct` guard.
4. `lumen-launch` `target = appflow` for on-demand flows (`appflow:StartFlow`, then poll the execution).
5. Capabilities in the release manifest: `source_type:salesforce/appflow` and `runner:appflow`. Until the manifest exists PRISM's `ADAPTER_SINCE` says `appflow` needs 0.5.0 (LUMEN's release order, D155), and Publish keeps the adapter with a note on older pins.
6. IAM on the shared job role (`JobRoleArn`): `appflow:DescribeFlowExecutionRecords`, `appflow:StartFlow` for on-demand and initial flows, and read on the landing prefix. The deploy role needs `appflow:CreateFlow`, `UpdateFlow`, `DeleteFlow`, `DescribeFlow`, `StartFlow` (CloudFormation activates scheduled flows with it), `StopFlow` and `TagResource` on the flows, and `appflow:UseConnectorProfile` on the connector profile; the publish preview lists these.

## Open questions

- Does the organisation allow AppFlow's own Salesforce app, or must the connector profile use its own connected app or external client app? (Owner: platform owner.)
- Who creates the landing bucket policy for `appflow.amazonaws.com`, and is the landing bucket one per account or per domain? (Owner: platform owner.)
- Is a weekly keys flow enough of a safety net for `query_all` objects, or should it be daily? (Owner: data steward.)
- Should AppFlow run history go into the central control tables (D83) as well as LUMEN's own load state? (Owner: platform owner, with the architect.)

## Sources

Checked 2026-12-09:

- AWS, Amazon AppFlow User Guide: Salesforce (connector, Bulk API 2.0 and REST choice, compound fields, deleted records); Flow triggers (schedule rates, incremental transfer, first run 30 days); Amazon S3 destination (prefix layout, aggregation, file types); EventBridge notifications (`AppFlow End Flow Run Report`); Amazon S3 bucket policies for AppFlow; Quotas.
- AWS, Amazon AppFlow API Reference: CreateFlow, DescribeFlowExecutionRecords, ExecutionRecord, StartFlow, Task (filter operators, `LOWER_BOUND` and `UPPER_BOUND`).
- AWS CloudFormation, `AWS::AppFlow::Flow` (FlowStatus, TriggerConfig, ScheduledTriggerProperties, SalesforceSourceProperties, S3OutputFormatConfig, PrefixConfig, AggregationConfig).
- Salesforce, REST API Developer Guide and Bulk API 2.0 guide: Recycle Bin retention (15 days) and `IsDeleted`.
