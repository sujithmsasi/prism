# Salesforce ingestion: Bulk API 2.0 and Pub/Sub API CDC (D107)

Design only; nothing here is built yet. It answers four questions (2026-12-08):

1. How is the Bulk API load planned? A common existing design is three Lambdas: one submits a SOQL query for the window since the last processed time, a second checks later whether the result is ready, downloads it and records the query id, window and status in a control table, and a third loads the data on Lambda or Glue by size.
2. The first big pull needs a cap on the window size, and deleted rows need handling (`queryAll` or `IsDeleted`). Is that supported on every Salesforce object?
3. How does the Pub/Sub API fit? (No design exists today.)
4. Step Functions should be optional, because jobs must line up with Control-M. Can Control-M monitor a Step Functions execution, for example through a script that checks its status and reports back?

The rule stays the same: **PRISM authors, tests and publishes; LUMEN runs; Control-M (through `lumen-launch`, D95) schedules; IRIS gates every deployment.** The source system is the business system (D57), for example `crm`. It has one `salesforce` ingestion method holding the connection, and each object picks its API on that method: `bulk_api`, `pubsub_api` or `appflow` (D104). AppFlow is built separately, in `docs/salesforce-appflow.md` (D112).

## The short answer

1. **Bulk API 2.0 keeps today's three steps**, as three LUMEN steps behind one adapter, `salesforce_bulk`:
   - **Submit**: write the window to the control table first, then submit one query job for `SystemModstamp` in `[window_start - overlap, window_end)`, then record the job id as `SUBMITTED`.
   - **Poll and download**: when the job is `JobComplete`, page through every result set with the `locator` until it is `null`, write each set to landing in S3, check the record count, and mark the window `DOWNLOADED`.
   - **Load**: D97's split, unchanged: staging on a Lambda, the datalake on that Lambda when the batch is within the small limits, else on Glue. The window advances **only when the load succeeds**.
   The small overlap is harmless, because the datalake merges on `Id` and skips rows whose record hash has not changed (D56).
2. **The first pull is cut into date slices** (for example 30 days of `SystemModstamp` each), one window per slice, loaded in order, and a catch-up after an outage is capped the same way. **Deletes are a per-object choice on the spec**: `query_all` (deleted rows come back with `IsDeleted = true`, but only while they are in the Recycle Bin, 15 days at most), `key_compare` (a scheduled Id-only extract compared with the datalake's current keys, for objects without `IsDeleted` or `SystemModstamp`, and as a safety net), or `none`. **Not every object supports both.** Most standard and custom objects have `IsDeleted` and `SystemModstamp`, but some (for example field history objects) do not, so onboarding reads the object's describe and offers only the modes that work.
3. **Pub/Sub API CDC is an always-on subscriber per object**, a small container on ECS Fargate. It receives Change Data Capture events, writes a file to landing about every 5 minutes, and keeps its replay id checkpoint in the run control tables. An hourly load takes the files to staging and the datalake. One Bulk extract does the initial load. An optional nightly Bulk reconcile catches anything the events missed. Alerts are declared per object (no files, CDC lag, failed or long jobs, reconcile gaps) and LUMEN implements them. Because Salesforce caps how many events it delivers a day (25,000 to 50,000 without the add-on, shared by every subscriber) and how many objects can be selected (5), **CDC is for the few objects that need fresh data; the Bulk API stays the default**.
4. **Control-M is the default orchestrator**: a submit job, a cyclic poll job with a timeout, and a load job, each running `lumen-launch`. **Step Functions is an optional choice per object or run group.** **Yes, Control-M can monitor it**, in either of two ways: BMC's Control-M for AWS Step Functions plug-in, where the organisation licenses it, or, as the baseline, `lumen-launch` with `target = step_functions`. That target starts the execution, polls its status every 30 to 60 seconds, prints each new step to the job output, exits 0 on `SUCCEEDED` and non-zero on `FAILED`, `TIMED_OUT` or `ABORTED`, and stops the execution if the Control-M job is killed.

## What Salesforce supports (checked 2026-12-08)

| Question | Answer | What PRISM does with it |
| --- | --- | --- |
| Can a Bulk API 2.0 query return deleted rows? | Yes: a query job with `operation: queryAll` returns records deleted by a delete or a merge (and archived Tasks and Events); `query` returns neither | `deletes: query_all` submits `queryAll` and selects `IsDeleted` |
| How long are deleted rows visible? | While they are in the Recycle Bin: 15 days at most, less if an administrator empties it. A hard delete (emptied bin, or a Bulk hard delete) leaves no trace for `queryAll` and raises no change event | A load that falls more than 15 days behind cannot see the deletes in between, so `query_all` objects also get a weekly `key_compare` by default, and the `window_behind` alert (default 6 hours) fires long before the 15 days run out |
| Does every object have `IsDeleted` and `SystemModstamp`? | No. Most standard and all custom objects have both. Field history objects (`<Object>History`) have only `CreatedDate`, and some setup and platform objects have no `IsDeleted` or are not replicable | Onboarding reads the describe: no `IsDeleted` means `key_compare` or `none`; no `SystemModstamp` means `LastModifiedDate`, else `CreatedDate` (append-only objects), else full extracts |
| Can the Bulk API query every object? | Most queryable objects. Bulk API 2.0 refuses `GROUP BY`, `OFFSET`, `TYPEOF`, aggregates, parent-to-child subqueries and compound address or geolocation fields (query their parts); child-to-parent fields work | The SOQL is generated from the spec's columns, never typed, so none of these appear. Compound fields are offered as their parts |
| Large results | Bulk API 2.0 chunks large queries by primary key on its own, where the object supports it (`isPkChunkingSupported`); `ORDER BY` and `LIMIT` turn that off | The generated SOQL has no `ORDER BY` or `LIMIT` |
| Paging the results | `GET .../jobs/query/{id}/results` with `maxRecords` and the `locator` from the `Sforce-Locator` header, until it is the string `null`; `Sforce-NumberOfRecords` gives each set's count. Results are gzip-compressed; column order follows the SOQL (API 50.0+) | Download pages by locator and records each locator, so a timed-out download resumes |
| Limits | 10,000 query jobs per rolling 24 hours, 1 TB of results per 24 hours, results kept 7 days after the job completes, 20 minutes to retrieve a result | A window whose results expired is resubmitted; LUMEN reports `DailyBulkV2QueryJobs` from `/limits` |
| Change event retention | Change events are kept for 72 hours; a replay id older than that may no longer work | A subscriber whose checkpoint is older than 60 hours (the default, inside the 72) recovers through a Bulk window (below) |
| Change event delivery allocation | Without the add-on: 5 selected entities across all channels, and 25,000 (Enterprise) or 50,000 (Performance, Unlimited) events delivered per rolling 24 hours, counted per subscriber across Pub/Sub API, CometD and event relays. The add-on removes the entity limit and adds 100,000 a day | Onboarding warns when an org is near its entity count; CDC is offered for objects that need minutes-fresh data |
| What a change event carries | A header (`entityName`, `recordIds`, `changeType`, `commitTimestamp`, `transactionKey`, `sequenceNumber`, `changedFields`, `nulledFields`, `diffFields`) and the record's fields. An update carries only the fields that changed. One event can list several record ids. Gap events (`GAP_CREATE`, `GAP_UPDATE`, ...) say a change happened without its values; `GAP_OVERFLOW` is sent when one transaction changes too many records. Updates to formula fields do not always raise an event | The datalake applies partial updates, refetches gap records, and reconciles overflow and formula drift with a Bulk window |

Sources are listed at the end.

## 1. Bulk API 2.0

### The three steps

Today's three-Lambda design maps one-to-one. `salesforce_bulk` is its own adapter: the extract steps are new, and its load step reuses D97's split, with the same code and limits, so D107 widens the split from CDC files to Salesforce Bulk results. The steps are LUMEN's, in one Lambda image with a `step` argument, so each one can run from Control-M or from Step Functions alike:

| Step | What it does | Control table after it |
| --- | --- | --- |
| `submit` | Skips if the object already has a window in flight. Otherwise computes the next window, writes it with status `PENDING` (a conditional write, so two submits cannot both win), creates the query job, and records the job id | `SUBMITTED` with `job_id`, `window_start`, `window_end`, `soql_digest`, `api_version` |
| `poll` (`poll_download` in the job config) | Reads the job's state. `UploadComplete` or `InProgress`: returns "not ready". `Failed` or `Aborted`: marks the window `FAILED` with Salesforce's error message. `JobComplete`: downloads | `DOWNLOADING`, then `DOWNLOADED` with `records`, `bytes`, `parts`, `manifest_uri` |
| `load` | D97's split on the downloaded parts: staging on the Lambda; the datalake on the Lambda within `on_lambda_when` (256 MB, 2,000,000 rows, 5,000,000 target rows by default), else the Glue job; a window over `whole_run_on_glue_above_mb` (512) is loaded end to end on Glue. When the datalake commit succeeds, the window is marked `LOADED` with a conditional write | `LOADED`; the watermark is the `window_end` of the latest `LOADED` window |

**Download.** Each result set (`maxRecords`, default 250,000, so a part stays well inside a Lambda's memory) is written as gzip CSV to `landing/<domain>/<system>/<object>/window=<start>_<end>/job=<job_id>/part-<nnnnn>.csv.gz`. The last locator and part number are saved after each part, so a download that reaches the Lambda's time budget (25 of its 30 minutes) returns "more" and the next poll carries on where it stopped. When the locator is `null`, a `_manifest.json` lists the parts with their record counts. The window becomes `DOWNLOADED` only when the counts add up to the job's `numberRecordsProcessed`; otherwise it is `FAILED` with both numbers.

**Reading.** The file has a header row of Salesforce field names. The spec maps each one to a snake_case column (`source` on the column, as for files), and types come from the describe at onboarding (`currency` and `percent` to decimal, `datetime` to a UTC timestamp, `boolean`, `date`, `id` and `reference` to text). The record hash leaves out `SystemModstamp` and `LastModifiedDate`, so a row touched without a business change adds no version. `record_effective_date` is the row's `SystemModstamp` (D59, `effective_date: column`).

### The window

```
window_start = previous window_end            (from load_state; initial_from on the first run)
window_end   = min(now - settle, window_start + max_window)
SOQL filter  = SystemModstamp >= window_start - overlap AND SystemModstamp < window_end
```

- **Overlap** (default 10 minutes) covers rows that commit late with an earlier timestamp. A query returns each record's current state, so a row read again in the overlap has the same values and the same `SystemModstamp`, and the hash skips it: the overlap never adds a version.
- **Settle** (default 2 minutes) keeps the window's end out of the last moments, where transactions are still committing.
- **`max_window`** (default 24 hours for incremental runs) caps a catch-up after an outage: the object is pulled in several windows, one after another, never one huge one.
- **One window in flight per object.** The next window starts only after the previous one is `LOADED`, so windows always load in order and the watermark never jumps over a failure.
- **A failed window is retried as the same window** (same start and end), never widened, so its result is the same set of rows.
- The window times are UTC, as Salesforce stores them.

### The first big pull

An object's first load (and any full reload a person starts) runs as **slices of `SystemModstamp`**, from `initial_from` (a date on the spec, or `earliest`, which reads `MIN(SystemModstamp)` first with one small query) up to the moment the reload started, `initial_slice_days` at a time (default 30). Each slice is an ordinary window: its own query job, control row, download and load, in order. That caps the size of every result and every load, makes a failure cost one slice rather than the whole pull, and keeps a big object inside the 1 TB a day of results by spreading slices across days when the estimate says so. Onboarding estimates the size from a `COUNT()` query (REST, not Bulk) and suggests the slice length so that a slice stays under about 5,000,000 rows. Initial slices go straight to Glue when they are over the split's limits, so the first load of a large object is a series of Glue runs.

A record changed while the initial load runs can land in two slices. That is safe: the later slice carries the later `SystemModstamp`, and slices load in order, so the newer state always arrives last.

### Deletes

The spec's `deletes` setting:

| Mode | How | Use it for |
| --- | --- | --- |
| `query_all` (default where the object has `IsDeleted`) | The query job uses `queryAll` and selects `IsDeleted`; a row with `IsDeleted = true` closes the key as a delete (tombstone, D58) at its `SystemModstamp` | Most objects |
| `key_compare` | On a schedule (`key_compare.schedule`, default daily), `SELECT Id FROM <object>` (Id only, so cheap) as its own Bulk job, compared with the datalake's current keys; keys missing from Salesforce are closed as deletes at the extract time | Objects without `IsDeleted`; as a safety net with `query_all` (weekly by default) for hard deletes and long outages |
| `none` | Deletes are not tracked | Append-only objects (history, logs) |

A `key_compare` run is refused when the Id extract returns far fewer keys than the datalake holds (default: closes more than 5% of current keys), because a permissions change or a failed extract looks exactly like a mass delete. The run stops with a control failure and the alert says how many keys it would have closed.

Merges: the losing records of a merge come back from `queryAll` as deleted, with `MasterRecordId` set when that field is selected. Onboarding adds `MasterRecordId` to the columns of objects that have it, so models can follow merges.

### Run groups

Bulk API objects can join a run group (D91 already allows them). The group's `submit` submits one query job per member (at most `max_parallel_jobs` at once, default 5), and its `poll` returns "ready" only when every member is `DOWNLOADED` or `FAILED`. Its `load` is the group's one Glue job (D91 fixes groups to `glue_spark`, and D103 gives a group one engine), so grouped members do not use the Lambda side of the split. A failed member does not hold the others: its window stays as it is and is retried in the group's next run, as D91 already does for a failed member.

### Restart and idempotency

| Failure | What happens next |
| --- | --- |
| Crash after the `PENDING` row, before Salesforce answered | The next `submit` finds a `PENDING` row older than 10 minutes with no job id, and submits the same window again. An orphan job, if Salesforce did create one, expires on its own |
| Crash during download | The next `poll` resumes from the saved locator |
| Results expired (7 days) before download | The window goes back to `PENDING` and is submitted again |
| Load failed | The window stays `DOWNLOADED`; the next `load` retries it from the same files; the watermark has not moved |
| Two schedulers fire at once | The conditional writes on the control row let only one step change a window's status |

### The control table

One row per object and window, in the run control tables (D63; in AWS, the central DynamoDB control tables of D83 once their API exists, LUMEN's S3 run state until then). It extends today's control table with the fields the restart rules need:

| Field | Notes |
| --- | --- |
| `object_id`, `window_start` | Key |
| `window_end`, `kind` | `kind`: `initial`, `incremental`, `reload`, `key_compare`, `reconcile` |
| `status` | `PENDING`, `SUBMITTED`, `DOWNLOADING`, `DOWNLOADED`, `LOADING`, `LOADED`, `FAILED` |
| `job_id`, `operation`, `api_version`, `soql_digest` | What was submitted |
| `locator`, `parts`, `records`, `bytes`, `manifest_uri` | Download progress and result |
| `load_engine`, `load_run_id`, `inserted`, `updated`, `deleted`, `unchanged` | From the load (D63 `table_audit`) |
| `attempts`, `error`, `updated_at`, `orchestrator_run_id` | Retries, last error, which Control-M order or Step Functions execution |

The object's watermark is the `window_end` of its latest `LOADED` window, so it lives on the same row as the status and cannot drift from it. `load_state` (hop `source_to_landing`) shows it as a copy, refreshed after each load, for the UI and other readers.

## 2. Pub/Sub API CDC

### What it is

Salesforce Change Data Capture publishes an event every time a record of a selected object is created, updated, deleted or undeleted, on a channel such as `/data/OpportunityChangeEvent`. The Pub/Sub API is the gRPC interface a program uses to subscribe to those events. The subscriber asks for up to 100 events at a time. Each event has a **replay id**, the event's position in the stream. A subscriber that stores the last replay id it processed can reconnect and continue from there, as long as the events are still kept (72 hours). So it is a change stream like Qlik's, but delivered as events instead of files, and an update carries only the fields that changed.

### The subscriber

One subscriber per object, deployed in the object's stack (D86) as an ECS Fargate service with exactly one task, from LUMEN's subscriber image:

- **Subscribe** with `replay_preset: CUSTOM` and the checkpointed replay id, or `LATEST` on the very first start. Request events in batches (`num_requested` up to 100) as fast as it can write them.
- **Decode** each event with its Avro schema (fetched by schema id once and cached), and turn it into one change row per record id: the header fields (`change_type`, `commit_timestamp`, `transaction_key`, `sequence_number`, `changed_fields`, `nulled_fields`, `replay_id`) plus the fields the event carries.
- **Write a file** to `landing/<domain>/<system>/<object>/pubsub/date=<yyyy-mm-dd>/<first_replay>-<last_replay>.jsonl.gz` every `flush_minutes` (default 5) or every `max_events_per_file` (default 50,000), whichever comes first. A quiet object writes no file.
- **Checkpoint after the write**: once the S3 put succeeds, write the file's last replay id, its `commit_timestamp` and the file name to the object's checkpoint row in the run control tables. A crash between the two repeats at most one file's events. They are removed on load by `(transaction_key, sequence_number, record_id)`, not by replay id, because Salesforce says replay ids can change after an org migration.
- **Keepalives**: when no events come, Salesforce sends an empty response with a recent replay id within 270 seconds. The subscriber checkpoints it too, so a quiet object's checkpoint never ages past the 72 hours.
- **One writer**: the service runs one task, stops the old task before starting a new one on deploy (minimum healthy 0%, maximum 100%), and holds a lease in the control tables, so two subscribers never read the same stream.

A Spark streaming job on EMR Serverless was the earlier proposal (D79). A container is cheaper and simpler for streams this small: the delivery allocation caps an org at tens of thousands of events a day without the add-on. A scheduled Lambda that drains the stream every few minutes was also considered. It would work, because events are kept 72 hours, but it reconnects every time and can wait up to 270 seconds just to learn that nothing is pending. The always-on task gives steadier latency for about the same effort.

### Loading the files

An hourly load (`load_every_minutes`, default 60) takes every file written since the last load, in replay order, through D97's split: staging on a Lambda, the datalake on the Lambda or Glue by size. The datalake apply differs from Qlik's in four ways, which LUMEN's `cdc/salesforce` reader and apply step handle:

| Event | Datalake |
| --- | --- |
| `CREATE`, `UNDELETE` | A new version with the event's fields |
| `UPDATE` | A new version made of the current version with the changed fields replaced and the `nulled_fields` set to null (a **partial image**); an unchanged business hash adds nothing |
| `DELETE` | Closes the key (tombstone, D58) |
| `GAP_*` | The record ids go to a refetch list; the load fetches them in one REST query (`WHERE Id IN (...)`, in batches) and applies them as full images |
| `GAP_OVERFLOW` | Starts a reconcile window on the object (below) from the event's commit time |

`record_effective_date` is `commit_timestamp`. Changes apply in `(commit_timestamp, transaction_key, sequence_number)` order. **A change whose effective time is older than the key's current version is skipped**: this is D61's sequence rule, keyed on effective time for Salesforce objects, and both engines must apply it. It matters where Bulk rows and events overlap (the initial load, a reconcile, a recovery window), so an older event never rewinds a newer Bulk row and a late file never rewinds a record.

### Initial load and recovery

- **Initial load, once.** The subscriber starts first (`LATEST`) and records its first replay id and time `T0`. Then one Bulk extract (the sliced initial load above) runs up to `T0 + overlap`, and the CDC files are applied after it. Ordering by effective time means a Bulk row never overwrites a newer change.
- **The subscriber was down too long.** If the checkpoint is older than `max_replay_age_hours` (default 60, inside the 72-hour retention) or Salesforce refuses the replay id, the subscriber does not guess. It raises a `cdc_replay_lost` alert, starts again from `LATEST`, and LUMEN queues a Bulk window from the checkpoint's `commit_timestamp` to the restart time. Nothing in between is lost.

### Optional nightly reconcile

`reconcile: nightly_bulk` on the spec adds a nightly Bulk window over the last `lookback_hours` (default 26) of `SystemModstamp`, compared with the datalake's current rows by `Id` and hash. Rows that differ are applied as corrections and counted. A count above `reconcile_gap` (default 0) raises the alert. This catches formula fields whose changes raised no event, gap events that could not be refetched, and anything an outage hid. With `deletes: key_compare` it also runs the Id comparison. It costs one Bulk query job a night per object.

### When to use which

| Need | Method |
| --- | --- |
| Daily or a few times a day, any volume | Bulk API (default) |
| Minutes-fresh data on a few busy objects, within the org's CDC allocation | Pub/Sub API CDC, with the nightly reconcile |
| An object without `SystemModstamp` or `LastModifiedDate` | Bulk API full extract, or `key_compare` |
| A managed copy with no extract code to run, or a flow the Salesforce team already runs | AppFlow (D112, `docs/salesforce-appflow.md`) |

A source system can mix them: its one `salesforce` method (D104) holds the connection secret, and each object picks `api: bulk_api`, `pubsub_api` or `appflow`.

## 3. Alerts, declared per object

The spec declares what should raise an alert and who hears about it. Alerts deliver through D63's channels, mapped to addresses per environment in config. They are separate from `notifications`, which reports run outcomes (failed, schema change, a daily digest), because an alert is a condition with a threshold that is checked whether or not a run happens, such as no files for an hour. LUMEN emits the metrics and runs the checks. PRISM renders the alarms into the object's stack (CloudWatch alarms on LUMEN's metrics, to the domain's notification topic), so publishing an alert change is a reviewed pull request like any other (D86).

```yaml
alerts:
  - {when: no_files, for_minutes: 60, during: business_hours, channel: crm_data_oncall}   # pubsub: subscriber alive but nothing written
  - {when: cdc_lag, over_minutes: 20, channel: crm_data_oncall}        # now minus the last applied commit_timestamp
  - {when: cdc_replay_lost, channel: crm_data_oncall}                  # pubsub: recovered through a Bulk window
  - {when: job_failed, channel: crm_data_oncall}                       # any step or load
  - {when: job_long, over_minutes: 45, channel: crm_data_oncall}       # a step or load still running
  - {when: window_behind, over_hours: 6, channel: crm_data_oncall}     # bulk: watermark age
  - {when: reconcile_gap, over_rows: 0, channel: crm_data_stewards}    # reconcile or key_compare corrections
```

`during: business_hours` uses the hours set on the domain; quiet objects can leave `no_files` out. Defaults are filled in at onboarding (failed and long jobs always; `cdc_lag`, `no_files` and `cdc_replay_lost` for Pub/Sub objects; `window_behind` for Bulk objects), so a person only changes thresholds.

## 4. In the spec and the job config

The spec says **which data**; the job config says **how it runs** (D90). Existing Salesforce specs (D53) keep loading: every new field is optional, so the fields and `alerts` are the next minor version of `prism-spec` (D90), and a spec that uses them needs a LUMEN release that reads that minor.

```yaml
# specs/<domain>/crm/opportunity.yaml (source block)
source:
  system: crm
  connector: salesforce
  api: bulk_api              # bulk_api | pubsub_api | appflow
  sobject: Opportunity
  extract: incremental       # full | incremental
  watermark_column: SystemModstamp     # default for incremental; LastModifiedDate or CreatedDate where the object lacks it
  initial_from: earliest     # new: a date, or earliest
  deletes: query_all         # new: query_all | key_compare | none
  soql_filter: "IsPrivate = false"   # new, optional: a checked boolean expression over spec columns only
  # pubsub_api only:
  # channel: /data/OpportunityChangeEvent
  # initial_load: bulk_api   # new: bulk_api | none
  # reconcile: nightly_bulk  # new: none | nightly_bulk
alerts: [...]                # new, as above
```

The job config gains a `salesforce` section, only on Salesforce jobs, so other job configs keep LUMEN 0.1.0's shape (the D97 and D99 rule):

```json
"salesforce": {
  "connection": {"ref": "PRISM_CRM_URL"},
  "api_version": "<pinned in config>",
  "bulk": {"overlap_minutes": 10, "settle_minutes": 2, "max_window_hours": 24,
           "initial_slice_days": 30, "max_records_per_part": 250000, "max_parallel_jobs": 5,
           "key_compare": {"schedule": "daily", "safety_net_schedule": "weekly", "max_close_pct": 5}},
  "pubsub": {"flush_minutes": 5, "max_events_per_file": 50000, "load_every_minutes": 60,
             "max_replay_age_hours": 60, "reconcile_lookback_hours": 26, "cpu": 256, "memory_mb": 512},
  "orchestration": "controlm"
}
```

`api_version` comes from config (`runtime.salesforce.api_version`) and is written into every job config, because a query's results must be fetched with the API version that created it. `key_compare.schedule` applies to objects with `deletes: key_compare`; `safety_net_schedule` to `query_all` objects. `connection.ref` is the system's `connection_ref`, the Secrets Manager secret LUMEN reads (OAuth client credentials or a JWT bearer key, never a password in the spec), as for JDBC (D99). New shared stack parameters for the subscriber: `EcsClusterArn`, `SubnetIds`, `SecurityGroupIds` (outbound HTTPS to Salesforce only).

**Onboarding.** Picking Salesforce, then Bulk API or Pub/Sub API, PRISM (through the system's connection, server side) lists the org's objects, reads the chosen object's describe, and fills in the columns with types, `watermark_column`, the delete modes the object supports, `MasterRecordId` where present, and the size estimate. For Pub/Sub it also checks that the object is selected for CDC and shows the org's entity count. Without a connection (the demo), the form takes the object name and a sample CSV, as today.

**Locally.** A synthetic generator (`data/synthetic/salesforce.py`) writes Bulk result parts with `IsDeleted` rows, and change-event files with partial updates, gaps and a delete. With those, Run now works on the local engines like the Qlik and DMS samples, and the reader and the partial-image apply are tested before LUMEN builds them (the D101 reference model gains the partial-image rule).

## 5. Orchestration

### Control-M (default)

Consistent with D94 and D95: PRISM renders one INI fragment per Control-M job and the Jobs-as-Code folder, and every job runs `lumen-launch`.

| Control-M job | `lumen-launch` | Ends OK when | Not OK when |
| --- | --- | --- | --- |
| `<PREFIX>_AWS_<domain>_<object>_SUBMIT` | `target = lambda`, `step = submit` | The window is submitted, or one is already in flight (it says so) | Salesforce refused the job (code 30) |
| `<PREFIX>_AWS_<domain>_<object>_POLL` (cyclic, every `poll_minutes`, default 2) | `target = lambda`, `step = poll_download` | The window is `DOWNLOADED` | The Salesforce job failed (30); still running after `poll_timeout_minutes` (31) |
| `<PREFIX>_AWS_<domain>_<object>_LOAD` | `target = lambda`, `step = load`; waits for the Glue run when the Lambda hands off | The window is `LOADED` | The load failed (30) |

The poll job uses a new exit code, **42: not ready yet, rerun on the interval**. The folder's `If` action on 42 reruns the job after `poll_minutes` until the timeout. That keeps no agent slot busy during a long extract, unlike a single job that waits. A run group renders the same three jobs once for the group. A Pub/Sub object renders only its hourly `LOAD` job and the nightly `RECONCILE` (submit, poll, load as above) when set; the subscriber itself is a service and is not scheduled.

### Step Functions (optional, per object or run group)

`orchestration: step_functions` in the Runtime panel (approved with the draft, written to the job config) publishes a Standard state machine in the stack instead of the three Control-M jobs:

```
Submit (Lambda) -> Wait poll_seconds -> Poll (Lambda) -> Choice
   not ready  -> Wait (loop; the state machine's TimeoutSeconds is the poll timeout)
   failed     -> MarkFailed -> Fail
   downloaded -> Load (Lambda; hands off with glue:startJobRun.sync when heavy) -> Succeed
Retry with backoff on throttling and Lambda service errors; Catch on every state -> MarkFailed
```

A run group uses a `Map` state over its members for submit and poll, with `MaxConcurrency = max_parallel_jobs`, then one load. Standard workflows (not Express, which stop at 5 minutes) are needed for waits that can last hours.

D94 dropped Step Functions as the dispatcher and said another orchestrator would be another renderer of the same plan. This is that renderer, offered per object or run group, with Control-M still the scheduler.

Control-M still starts it, so every job keeps one place for schedules, dependencies and alerts. There are two ways to monitor it:

- **BMC's Control-M for AWS Step Functions plug-in**, where the organisation licenses it. It is a separate plug-in, installed on an agent (Agent 9.0.21.080 or later, with Java and the Automation API), with a connection profile per account (assume-role supported from version 1.0.05). It starts the state machine, monitors its status, adds the execution's log to the job output, and supports reruns. PRISM can render that job type instead of a `lumen-launch` job (`orchestration.controlm.step_functions_job: plugin`).
- **`lumen-launch` with `target = step_functions`** (baseline, no plug-in needed):
  1. `StartExecution` with the execution name set to the run key (job name and business date, D95). For a Standard workflow that call is idempotent: the same name and input while the execution runs returns the same execution. So a Control-M rerun **attaches** to a running execution instead of starting a second one, the rule D95 set for Glue. A closed execution with that name means this run already happened; the launcher reports its result instead of failing to start.
  2. `DescribeExecution` every `poll_seconds` (default 30, at most 60), with retries on throttling as for Glue.
  3. `GetExecutionHistory` after each poll, printing each newly entered or failed state as one JSON line (state name, time, error), so the Control-M output shows the steps.
  4. Exit 0 on `SUCCEEDED`; 30 on `FAILED`, with the failing state's error and cause; 31 on `TIMED_OUT`; 32 on `ABORTED`; 21 when the status stays unknown after retries.
  5. On SIGTERM, SIGINT or SIGHUP (the Control-M job killed), `StopExecution`, then exit 32.

`exit_codes = legacy` maps these to today's codes as D95 does.

## Connection and object import (D110, built)

A Salesforce method's connection is entered once, on the source system's **Connection and objects** tab. PRISM signs in, lists the org's queryable objects (describeGlobal, with approximate record counts from `/limits/recordCount`, a cached snapshot that can be far off), and imports the chosen ones as drafts built from each object's describe, stating each object's exact `SELECT COUNT()` at import (D123), the way database tables are imported (D49). Nobody copies field lists by hand.

**Sign-in flows** (checked 2026-12-08). Salesforce restricts new connected apps by default from Spring '26 and points new integrations to external client apps, which offer only OAuth flows without a password. It retires the OAuth username-password flow for connected apps on 2027-02-20. So PRISM offers, in this order:

| Flow | Fields | Token refresh |
| --- | --- | --- |
| `client_credentials` (recommended) | My Domain URL, consumer key, consumer secret; the app runs as one integration user (Run As) | No refresh token is issued; a refused call (401 `INVALID_SESSION_ID`) requests a new token and repeats once |
| `jwt_bearer` (recommended) | My Domain URL, consumer key, integration username, private key (PEM text, or a file path locally) matching the certificate on the app | Each request signs a new three-minute RS256 assertion (`iss` consumer key, `sub` username, `aud` login or test URL) |
| `refresh_token`: Sign in with Salesforce (recommended, D111) | Instance URL only: the person signs in on the org's login page and PRISM keeps the refresh token; the consumer key comes from config (or Advanced, which also takes a pasted refresh token and an optional consumer secret) | The refresh token is exchanged for an access token whenever one is needed or refused |
| `password` (fallback, retiring) | My Domain URL, consumer key and secret, username, password, optional security token | As client credentials. The UI warns that it retires on 2027-02-20 and is blocked by default in newer orgs |

When a token response carries `expires_in`, the token is renewed a minute before it runs out. Tokens stay in memory for the process and are never written to disk or logged.

**The secret.** One JSON document, the same locally and in AWS:

```json
{"flow": "client_credentials", "instance_url": "https://<my-domain>.my.salesforce.com",
 "client_id": "<consumer key>", "client_secret": "<consumer secret>", "api_version": "68.0"}
```

Other flows use `username`, `private_key` (PEM, newlines as `\n`), `refresh_token`, `password`, `security_token` and `audience`. Locally PRISM keeps it encrypted in its own store under the method's `connection_ref` (D111, below); a value set in the environment or `.env` is still read and moves into the store when the form saves. A blank secret on the form keeps the saved one, and fields the chosen flow does not use are dropped. In AWS the Secrets Manager secret of the same name holds the same JSON, put there by the deployment (D111, below), and the job config names only the secret: `"salesforce": {"connection": {"ref": "PRISM_CRM_URL"}, "api_version": "68.0"}` (run group members carry the same block). `api_version` comes from `config.yaml` (`salesforce.api_version`, default 68.0, Winter '27); the secret's own `api_version` pins it for listing only.

**What a draft gets from the describe.** Every field the Bulk API can return, typed (`currency`, `percent` and `double` to `decimal(p,s)` from the describe, `datetime` to timestamp, `date`, `boolean`, `int`, `long` to bigint, everything else to string). Compound `address` and `location` fields are left out because their parts are fields of their own, and `base64` bodies because the Bulk API does not return them; the draft's description lists what was left out. Column names drop `__c` and become snake_case, with the field name kept as `source`. Key `Id`; watermark the first of `SystemModstamp`, `LastModifiedDate`, `CreatedDate` (none: a full extract), which is also the datalake's `record_effective_date` column (D59); `deletes` as in the table above (`query_all` when the object has `IsDeleted`, else `none` for an object whose only time is `CreatedDate`, else `key_compare`). A Pub/Sub import needs a change event entity (`<Object>ChangeEvent`, `<Name>__ChangeEvent` for custom objects) and sets `channel`; the object must still be selected for Change Data Capture in Setup. `deletes` is the first of D107's new spec fields and applies to `bulk_api` only.

**Without an org.** "Use the demo org" points the connection at a built-in stand-in (`mock://demo-org`) with standard, custom, history and share objects, so the flow works and is tested with no network. A Salesforce Developer Edition org can be used on a laptop the same way as a real one.

**What LUMEN mirrors (0.5.0).** Read the secret named by `salesforce.connection.ref` (the JSON above) with `secretsmanager:GetSecretValue`; implement the `refresh_token` grant first (Sign in with Salesforce is the default flow since D111: POST `grant_type=refresh_token`, `client_id`, `refresh_token`, and `client_secret` when the secret has one, to `<instance_url>/services/oauth2/token`), then `client_credentials` and `jwt_bearer` (`password` for parity); the same code serves REST and Bulk calls in Lambda and in Glue, so Glue's own Salesforce connection is not used. A refresh token answered with `invalid_grant` was revoked or expired: fail the run with "sign in again" rather than retrying; treat a 401 `INVALID_SESSION_ID` as "sign in again and repeat once", including in the middle of a Bulk result download, where a long download can outlive the session; keep tokens in memory only and mask the secret in logs; use the job config's `api_version` for every call of a query job. JWT signing needs an RSA library (PRISM uses `cryptography`).

**New object and several orgs (D124).** New object on a Salesforce system picks the object from the org (searchable list, Fetch objects) and drafts it from the describe, with the extract either "Full first pull, then only changes since the last pull" or "Full every run". The Connection and objects tab reads the org's list only when someone searches or clicks Browse, and pages it 50 at a time. A source system can hold several named connections besides `default` (for example a second org or a second integration user); each has its own secret `PRISM_<SYSTEM>_<NAME>_URL` and sign-in, and an object's `source.connection` picks one.

## Sign in with Salesforce (D111, built)

In many organisations developers get no consumer secret: AWS's own Salesforce connections (Glue, AppFlow) ask only for the instance URL, open the org's login page in a window, and keep the tokens they get back. PRISM does the same with the OAuth 2.0 web server flow and PKCE.

1. On Connection and objects, the default flow is **Sign in with Salesforce (browser)**. Type the org's My Domain URL (or `https://login.salesforce.com`, `https://test.salesforce.com` for a sandbox) and click **Sign in with Salesforce**.
2. PRISM opens `<instance>/services/oauth2/authorize` in a window with `response_type=code`, the app's consumer key, the callback URL, a one-time `state`, an S256 `code_challenge` and scope `api refresh_token`.
3. The person signs in with their Salesforce user and allows access. Salesforce sends the window back to `http://localhost:<port>/api/salesforce/oauth/callback` with a code.
4. PRISM trades the code (with the PKCE verifier) for tokens, reads who signed in from the identity URL, and saves `{"flow": "refresh_token", "instance_url", "client_id", "refresh_token", "username"}`, encrypted. The window tells the PRISM tab and closes; the tab also polls, in case the window cannot reach it. A code and a state work once; an unfinished sign-in is forgotten after ten minutes.

**The org's app (one per org, made once by a Salesforce admin).** An external client app with OAuth on: callback URL `http://localhost:8000/api/salesforce/oauth/callback` (plus `http://localhost:5173/...` for the UI's dev server, or the URL the form shows), scopes "Manage user data via APIs (api)" and "Perform requests at any time (refresh_token, offline_access)", PKCE required, and in its policies a refresh token policy of **valid until revoked**: a policy such as "expire if not used for 30 days" breaks a job that runs less often. "Require secret for web server flow" and "Require secret for refresh token flow" can be turned off, since PKCE protects the code; if the app keeps them, the consumer secret goes in an env var named by `salesforce.oauth.client_secret_env`, and it is saved in the connection so the runtime can refresh too. Salesforce accepts `http` callback URLs only for `localhost`: it refuses to save `http://127.0.0.1:8010/...` on the app. So PRISM always sends and shows the callback on `localhost` with PRISM's port (`http://localhost:8010/api/salesforce/oauth/callback` when PRISM runs on port 8010), even when PRISM is opened at `127.0.0.1`; the tab still hears the window close (D119). When PRISM runs behind an https address, `salesforce.oauth.redirect_uri` sets the callback URL, and the form warns about an `http` callback on any host other than localhost.

```yaml
# config.yaml
salesforce:
  api_version: "68.0"
  oauth:
    client_id: "<consumer key of the org's app for PRISM>"
    # client_secret_env: PRISM_SALESFORCE_CONSUMER_SECRET   # only if the app requires the secret
    # redirect_uri: http://localhost:8000/api/salesforce/oauth/callback   # when the app lists another URL
```

**Refresh token rotation (D122).** When the app has refresh token rotation on, each refresh answers with a new refresh token and revokes the one used. PRISM signs in with the new one from then on and saves it in the connection in place of the old one (only the token changes, and only while the connection still holds the old one), and token requests in the process are serialised so two runs never spend the same token. Rotation still breaks any other copy of the same connection (another machine, or the same JSON in `.env` or Secrets Manager): only the newest token works. A user also keeps at most 5 sign-ins per app; a sixth revokes the oldest.

**Errors the form explains.** A callback URL not on the app (`redirect_uri_mismatch`), access not allowed in the window (`access_denied`), an app blocked or not assigned to the user, no refresh token back (the `refresh_token` scope is missing), and later a revoked or expired refresh token (`invalid_grant`: sign in again).

**Without an org.** Typing `mock://demo-org` opens a local stand-in for the login page ("Allow as demo.user@example.com"); the stand-in org checks the PKCE verifier, the redirect URI and single use like Salesforce. The stand-in page answers only for a demo sign-in PRISM started and links only to that sign-in's own callback URL, never to a URL from the query string.

**Safety.** The start, the callback and the stand-in page answer only on this machine, like other connection writes. The sign-in pages are sent with `no-store`, `X-Frame-Options: DENY` and a content security policy that loads nothing else. The access token from the code exchange is used once, for the identity URL, and only when that URL is on the org's host or a `salesforce.com` host over https. The server's console access log shows the callback's `code` and `state`; both work once, and the code is useless without the PKCE verifier, which never leaves the server.

**Where the secret is kept.** `prism/core/secret_store` keeps each connection JSON in `warehouse/_prism/secrets.db`, encrypted with Fernet (AES with an HMAC check). The key is `PRISM_SECRET_KEY` when set, else a key file made on first use in the user's own settings folder (`%APPDATA%\prism\secret.key` on Windows, `~/.config/prism/secret.key` elsewhere), readable by the owner only. Copying the warehouse folder leaks nothing; losing the key means signing in again, and the form says so.

## Secrets in AWS: put there by the deployment (D111, design; built next)

PRISM never writes to AWS: it opens pull requests to domain repositories, and every deployment goes through IRIS. The secret reaches Secrets Manager the same way.

- **One secret per source system and environment.** All objects of a Salesforce method share its `connection_ref`, so the secret cannot sit in a per-object stack. Publish adds one shared stack per domain repository, `connections`, that declares an `AWS::SecretsManager::Secret` for each `connection_ref` the published jobs name, with `DeletionPolicy: Retain`, tags and the job roles' read access, and no secret value in git (a fixed placeholder `{"flow": "pending"}` that the stack never changes again).
- **Each environment signs in to its own org.** Preprod reads a sandbox and prod the production org, so a refresh token from a developer's laptop is never copied upwards. After the stack is deployed, the environment's secret is filled once by someone allowed to sign in to that org: through IRIS's deployment step when it offers the same sign-in, or by an administrator with `aws secretsmanager put-secret-value` and the JSON format above. A job finding the placeholder fails with "connection not signed in for this environment".
- **Rotation.** Signing in again replaces the value; revoking the app's tokens in Salesforce stops every job on the next refresh. If the runtime's app has refresh token rotation on, every refresh must write the new token back to the secret under a lock (Lambda and Glue jobs refresh in parallel); otherwise the app the runtime signs in through keeps rotation off (D122).

This part is a design until the connections stack and IRIS's step are built.

## Pulling records locally (D120, built)

Run now on a `bulk_api` or `rest_api` object reads the org itself, with the source system's saved connection, so a
spec can be checked against real records before it is published. LUMEN does the same in AWS once its Bulk steps
ship; nothing here calls AWS.

| | Bulk API 2.0 (`bulk_api`) | REST API (`rest_api`, new) |
|---|---|---|
| Read | a query job (`queryAll` for `deletes: query_all`), polled until `JobComplete`, CSV read through `Sforce-Locator`, job deleted | `/query` (or `/queryAll`) pages of up to 2,000 records through `nextRecordsUrl` |
| Suits | large objects (one job, parallel inside Salesforce) | small objects (no job to wait for) |
| Cannot read | compound and base64 fields (drafts leave them out) | the same fields are left out, so the files match |

Run options:

- **Pull changes** (default): `<watermark field> > last window_end - 10 minutes AND <watermark field> <= window_end`.
  The first pull reads the whole object up to window_end.
- **Pull the whole object**: ignores the watermark; Reprocess does the same. Records that did not change add no
  version, because the record hash leaves out `SystemModstamp` and `LastModifiedDate`.
- **Compare Ids for deleted records** (`deletes: key_compare`): reads every Id and closes current datalake versions
  whose Id is gone, refused when that would close more than 5% of them.
- **Change records in the demo org, then pull** (demo org only): three changed, two added, one deleted, one saved
  without a change.

Records land under `landing/salesforce/<domain>/<system>/<object>/load_date=<date>/` as CSV parts
(`salesforce.part_rows`, 50,000), written in Bulk API 2.0's formats for both APIs (null empty, `true`/`false`,
datetimes ending in `Z`). Each part loads through the normal pipeline: staging, tests, datalake with SCD2 versions
dated by `SystemModstamp`. The watermark (`warehouse/_prism/salesforce_watermarks.json`) moves to window_end only
when every part loaded. A Bulk job that fails or runs past `salesforce.bulk_timeout_seconds` (900) stops the run
and leaves the watermark where it was.

Not built locally: D107's date-sliced first pull (a large object is read in one window) and the control table rows.
Pub/Sub has its own local run (D121, below).

## Listening to Pub/Sub locally (D121, built)

Run now on a `pubsub_api` object listens to the object's change event channel for 2 or 5 minutes, so change data
capture can be tried against a real org before LUMEN's subscriber exists.

1. Install the optional libraries once: `pip install -e ".[salesforce-pubsub]"` (`grpcio`, `protobuf`, `fastavro`).
2. In Salesforce Setup, open **Change Data Capture** and move the object (for example Account) to **Selected
   Entities**. A Developer Edition org allows 5 selected entities.
3. Import the object with the Pub/Sub API on the source system's Connection and objects tab, and publish it.
4. Run now with **Pull the whole object with the REST API** once, for the initial load.
5. Run now with **Listen for changes for 2 minutes**, and while it listens, edit, create or delete a record of that
   object in Salesforce. When the window ends, the changes load: a new datalake version for each edited record, a
   new record, a closed version for a deleted one.
6. Listen again later: it starts after the last event loaded, so changes made in between are not missed (Salesforce
   keeps events for 3 days).

How a listen works: PRISM subscribes with the saved connection's access token (gRPC, `api.pubsub.salesforce.com`,
port 7443, which must be open from the laptop). For each record Id the events name, the last change wins: created,
updated and undeleted records are read again by Id through REST and loaded as one file; deleted records, and records
the read no longer returns, are closed in the datalake. A gap overflow (too many changes for Salesforce to send one
by one) logs a warning to pull the whole object. The replay id moves only after a successful load.

On the demo org, **Change records in the demo org while listening** changes records and loads the events at once.

## What LUMEN needs

A short list for LUMEN's own project:

1. A `salesforce` connector: OAuth from the secret named by `connection.ref` (with refresh token rotation on, the new refresh token goes back to the secret under a lock, D122), describe, REST `COUNT()` and `Id IN` queries, Bulk API 2.0 query jobs (`query` and `queryAll`), result paging by locator into gzip CSV parts with a manifest.
2. The `salesforce_bulk` adapter: the `submit`, `poll_download` and `load` steps in the Lambda image, the window rules, sliced initial loads, `key_compare` with its guard, and the control table rows with conditional writes. A `salesforce_rest` adapter (D120) reads small objects with REST query pages on the same windows, either as its own step or as a mode of the Bulk step; PRISM's local pull (`prism/core/salesforce_pull.py`) shows the window, file and value rules both should follow.
3. A `cdc/salesforce` reader and the partial-image apply (changed and nulled fields onto the current version, gap refetch, overflow reconcile, ordering by commit time and sequence).
4. A subscriber image for ECS Fargate (Pub/Sub API gRPC client, Avro decoding, file flush, replay checkpoint, keepalive checkpoint, lease, metrics), and the nightly reconcile. The subscriber needs new LUMEN dependencies (a gRPC client, an Avro library, and an HTTP client for OAuth and REST); they are pending approval in LUMEN.
5. Metrics for the alerts (files written, last commit time applied, checkpoint age, window age, step durations, reconcile corrections), with names PRISM can render alarms on.
6. `lumen-launch`: exit code 42 for "not ready yet", `target = step_functions` as above, and `step` passed to the Lambda.
7. Capabilities in the release manifest (D90), using its existing prefixes: `source_type:salesforce/bulk_api`, `source_type:salesforce/pubsub_api`, `runner:salesforce_bulk` and `runner:salesforce_subscriber` (an adapter id appears in the manifest as `runner:<adapter id>`, like `runner:lambda_pyiceberg`), plus the `spec_schema` minor with the new fields. Step Functions gets no capability id: the state machine calls the same Lambda steps, and `target = step_functions` belongs to `lumen-launch`, which has its own version. Publish checks them as D90 says: once the manifest exists, Publish is blocked when the pinned release lacks a capability, and names the first release that has it. Until then, PRISM's `ADAPTER_SINCE` table warns, as D97 does for the split.

**Timing (LUMEN's release order, 2026-12-17, D153).** Bulk API, REST API and AppFlow in LUMEN 0.5.0, with D123's record-count rule; Pub/Sub API in 0.6.0. 0.3.0 is the model runner and 0.4.0 is JDBC. `lumen-launch` is not built yet, so the Control-M jobs above (and the `lumen-launch` way of monitoring Step Functions) wait on it. Until it exists, a Bulk object can run on Step Functions monitored by BMC's plug-in where licensed, or on scheduled Lambda invocations as in the existing three-Lambda design.

## Steps

1. Spec fields, onboarding from the describe (with a stub org for tests), the synthetic generator, and local runs of Bulk parts and change-event files on both engines.
2. Publish: the `salesforce` job config section, the Control-M fragments and folder jobs with the poll's `If` on 42, alarms from `alerts`.
3. The subscriber's stack resources and shared parameters.
4. Step Functions as the optional orchestration, and the plug-in job type behind config.
5. The matching LUMEN releases (0.5.0 for Bulk, REST and AppFlow, 0.6.0 for Pub/Sub, and `lumen-launch` for Control-M), then a test against a Salesforce Developer Edition org with synthetic records only.

## Open questions

- Is the organisation's CDC add-on licensed, and how many entities are already selected? That decides how many objects can use Pub/Sub. (Owner: domain owner.)
- Does the Control-M team license the AWS Step Functions plug-in, or should `lumen-launch` be the only way? (Owner: platform owner.)
- Which OAuth flow does the organisation allow for integration users (client credentials or JWT bearer, D110), and is there one integration user per domain? (Owner: platform owner.)
- Who signs in for preprod and prod, and does IRIS host that sign-in or does an administrator fill the secret (D111)? Does the org's app allow a refresh token policy of "valid until revoked"? (Owner: platform owner.)
- Does today's control table already live in the central DynamoDB control tables, and can the window rows go there? (Owner: platform owner, with the architect.)
- Should field history objects (`<Object>History`) be onboarded as append-only objects of their own? (Owner: data steward.)
- Is hourly the right load interval for CDC objects, or do some need the file-arrival trigger of D97? (Owner: domain owner.)

## Sources

Checked 2026-12-09 (D111):

- Salesforce, OAuth 2.0 Web Server Flow for Web App Integration; external client app OAuth settings ("Require Proof Key for Code Exchange (PKCE) Extension", "Require secret for Web Server Flow", "Require secret for Refresh Token Flow"); refresh token policies.
- AWS Glue, Configuring Salesforce connections and Set up the Authorization Code flow for Salesforce (the AWS managed app asks only for the instance URL and stores the tokens in a Secrets Manager secret; the Glue job role needs `PutSecretValue` on it).

Checked 2026-12-08:

- Salesforce, OAuth 2.0 Client Credentials Flow for Server-to-Server Integration; OAuth 2.0 JWT Bearer Flow; external client apps; Spring '26 restriction on creating connected apps; the 2027-02-20 retirement of the username-password flow for connected apps; Winter '27 developer guide (API 68.0).

- Salesforce, Bulk API 2.0 and Bulk API Developer Guide: Understanding Bulk API 2.0 Query; Create a Query Job; Get Results for a Query Job; Bulk API and Bulk API 2.0 Limits and Allocations.
- Salesforce, REST API Developer Guide: sObject Get Deleted (15-day delete log).
- Salesforce, Pub/Sub API: Subscribe RPC Method; Event Message Durability.
- Salesforce, Change Data Capture Developer Guide: Change Data Capture Allocations; ChangeEventHeader Fields; General Considerations.
- AWS, Step Functions API Reference: StartExecution. AWS Lambda quotas (30-minute timeout).
- BMC, Control-M for AWS Step Functions.
