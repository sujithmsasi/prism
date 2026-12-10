# A separate runtime, and run groups (D79 to D81)

Status: design only. Nothing here is built yet. It changes where the Spark runner of D64 lives and how runs are dispatched; it does not change the spec.

> **Partly replaced by D83** (`docs/aws-integration.md`): LUMEN is a versioned library that each domain repository pins, not a central runtime; PRISM opens pull requests in domain repositories and receives nothing from LUMEN; runs, watermarks and SLAs move to a future central control service, and Control-M runs the jobs. Size classes, run groups with one run per spec, units per domain, engine and size, and the adapter list still hold.

## The short answer

- **PRISM becomes the control plane; a separate project, LUMEN, becomes the runtime.** PRISM keeps the specs, the UI, approve and publish (release records go to IRIS, D82), the object registry, run control, SLAs and lineage. The runtime, LUMEN (Lakehouse Unified Multi-Engine Nexus, in its own repository), executes runs on whichever technology suits the source: Lambda with PyIceberg, Glue or EMR Serverless Spark, AppFlow provisioned through CloudFormation, and the local engines for development.
- **They talk through a versioned contract, not shared code.** PRISM sends a *run request* (JSON); the runtime sends back *run events* and a final *result manifest*. PRISM writes its run control tables from those; the runtime never writes PRISM's database.
- **One runner codebase, deployed as separate units per domain (D81).** Each domain gets its own job definitions per engine and size (for example `finance-accounting-spark-small`), with its own IAM role, sizing, concurrency limit, cost tags, alarms and release pin; a heavy or sensitive source system can get its own unit. Never one deployment for every domain, and never one job per spec. Tracking is per spec because every spec in a request gets its own `run_id`, status, counts, controls, logs and metrics.
- **Each spec has a size class (small, medium, large), measured, not guessed (D81).** Before the first run it comes from the onboarding profile; after that from run history. Thresholds per engine live in config. A spec that outgrows its class is flagged and a move is suggested; nothing moves silently.
- **The engine is chosen by routing rules in config**, from the source type, the Salesforce API, the load pattern and the expected size, never by the spec.
- **Run groups** let a person pick small specs in the UI and club them into one execution. A grouped run is still one run row per spec, so per-spec status, errors and metrics stay separate. The saving is the per-run minimum and start-up time: 69 small JDBC tables in one Glue run instead of 69.

## Why split the runtime out

| Reason | What it means |
| --- | --- |
| Different dependencies | PRISM is FastAPI, React, Pydantic and an LLM client. The runtime is PySpark, Java, the Iceberg runtime jars, AWS SDKs, a Pub/Sub gRPC client and CloudFormation templates. Keeping them apart keeps PRISM installable on a laptop without Java. |
| Different deploy targets | A Glue script bundle, Lambda container images, an EMR Serverless application and CloudFormation stacks, each with its own release. PRISM deploys as one web app. |
| Grows by technology | Each new source type adds an adapter in the runtime. PRISM only learns its name, capabilities and limits. |
| Least privilege | The runtime holds the roles that read sources and write the lake. The control plane needs metadata and read-only previews. A compromise of the UI does not reach source credentials. |
| Testable on its own | Every adapter passes the same conformance suite on the same synthetic fixtures (the D64 "both engines give identical tables" test, generalised). |

The risk is contract drift between two repositories. It is handled by a versioned contract with JSON Schemas, a conformance suite that runs in both repositories' CI, and the run recording which contract and adapter versions produced it.

## Who does what

| Concern | PRISM (control plane) | Runtime |
| --- | --- | --- |
| Specs, drafts, approve and publish (D78, D82) | Owns | Reads the published spec by digest |
| Object registry, schedules, run groups | Owns | Never sees groups as config, only a request with several items |
| Deciding what runs and when (schedule, file arrival, Run now, backfill) | Owns | |
| Engine selection | Owns the routing rules and records the reason | Publishes each adapter's capabilities and limits |
| Extract and land (file copy, JDBC, CDC files, Bulk API, AppFlow, Pub/Sub) | | Owns (connectors) |
| Landing to staging to datalake to base, load patterns, Iceberg MERGE | | Owns |
| Built-in and spec controls | Defines them in the spec | Runs them and reports each result |
| Watermarks and snapshot state (`load_state`) | Stores; sends the current state in the request; commits the new state on success | Stateless: reads the state from the request, returns the new state |
| Run control, audit counts, control results | System of record, written from events | Emits events |
| Logs and metrics | Links to them per run | Writes them, tagged with `run_id` and `object_key` |
| SLA and freshness | Checks run control against the spec | |
| Lineage | From specs and models; optional OpenLineage export | Optional OpenLineage run events per item |
| Infrastructure for engines | | Owns its CloudFormation or CDK per adapter |
| Table previews in the UI | Read-only PyIceberg reads through core | |

Keeping the runtime stateless (state in, state out) means a crashed or lost execution cannot corrupt the watermark: PRISM advances `load_state` only after it receives that item's success. Re-reading the same snapshots or the same watermark range is safe because every MERGE is idempotent (D63). PRISM also never dispatches two items for the same table at the same time, which avoids Iceberg commit conflicts.

## The contract

The contract is a set of JSON Schemas in the runtime repository, published as a small pure-Python package (Pydantic models plus the schemas, no Spark) that PRISM pins by major version. The name of each document carries its major version: `run-request/v1`, `run-event/v1`, `run-result/v1`. Adding an optional field is a minor change; removing or changing a field is a new major version. Each adapter declares which majors it accepts, and PRISM sends the highest one both support. (Adding that package to PRISM is a new dependency, to approve when phase 2 starts.)

### Run request

One request is one execution. A single spec run is a request with one item; a group run is a request with several. The shape is the same, so the runtime has one code path.

```json
{
  "contract": "run-request/v1",
  "request_id": "rq_01JE6Z8Q...",
  "environment": "dev",
  "business_date": "2026-12-03",
  "run_type": "scheduled",
  "adapter": {"id": "glue_spark", "version": "1.4"},
  "unit": "finance-accounting-spark-small",
  "group": {"group_id": "grp_aps_daily_small", "group_run_id": "gr_01JE6Z8R...", "max_parallel": 4, "failure_policy": "continue"},
  "settings": {
    "landing_columns": {"batch_id": "batch_id", "load_timestamp": "load_timestamp", "record_hash": "record_hash"},
    "scd2": {"columns": {"effective_from": "record_effective_date", "effective_to": "record_expiration_date", "is_current": "latest_row_indicator"}, "flags": {"current": "Y", "expired": "N"}},
    "catalog": {"name": "lake", "warehouse_env": "RUNTIME_WAREHOUSE"}
  },
  "items": [
    {
      "run_id": "run_01JE6Z8S...",
      "kind": "object",
      "object_id": "01JDX3...",
      "object_key": "finance_accounting.aps.paninfo",
      "attempt": 1,
      "spec": {"version": 7, "digest": "sha256:9f2c...", "uri": "<spec registry>/finance_accounting/aps/paninfo/v7.yaml"},
      "inputs": {"files": []},
      "state": {"staging_to_datalake": {"last_snapshot_id": 6152093345511201234}, "source_to_landing": {"last_watermark_value": "2026-12-02T23:59:59Z"}},
      "timeout_seconds": 900
    }
  ],
  "events": {"sink": "eventbridge", "target_env": "RUNTIME_EVENT_BUS"},
  "result_uri": "<run store>/rq_01JE6Z8Q.../result.json"
}
```

Points that matter:

- **The spec travels by reference and digest.** The runtime fetches the spec and refuses to run if its digest differs. That is the "the released artefact is the one that was tested" control (D78, now checked in IRIS under D82), enforced where the data is written.
- **Names come from config, not from the runtime.** Landing columns, SCD2 column names and flags are in `settings`, so another organisation's standard needs no runtime change (CLAUDE.md data standards).
- **No secrets in the request.** Connection details are names of secrets (as the spec already has them); the adapter's role resolves them.
- **`kind`** is `object` today and `model` later, so models on Spark (D66) become requests too.

### Run events

The runtime emits events while it works. They are for live progress (the run log window of D65) and for writing run control as the run goes.

| Event | When | Payload |
| --- | --- | --- |
| `request.accepted` | The adapter took the request | Execution id (Glue job run id, Lambda request id, AppFlow execution id), adapter version |
| `item.started` | An item begins | `run_id`, start time |
| `item.layer_completed` | A layer committed | Layer, rows in, inserted, updated, deleted, unchanged, total and current rows, Iceberg snapshot id (one `table_audit` row) |
| `item.control_result` | A control ran | Control id, layer, severity, criterion, expected, actual, result state (one `control_result` row, and evidence when the run is evidence) |
| `item.log` | Optional, batched | Log lines for the live window |
| `item.finished` | An item ends | Status, error class and message, new `state` per hop, batch ids, duration, cost share |
| `request.finished` | The execution ends | Overall status, cost, counts per status |

Every event carries the same envelope: `contract`, `event_id` (ULID), `sequence` within the request, `time` (UTC), `request_id`, `group_run_id`, `run_id` (for item events), `object_id`, `object_key`, `environment`, `adapter` and its version, `spec_digest` and `execution_id`.

Delivery is at least once and may arrive out of order, so PRISM ingests by `event_id` (duplicates ignored) and orders by `sequence`. Events can be lost (a crashed Lambda, a full queue), so the **result manifest** at `result_uri` is the record: the runtime writes it last, with every item's final status, counts, control results and new state. PRISM reconciles each request against its manifest; an item with no final event and no manifest after its timeout is marked `failed` with `lost` as the reason, and its state is not advanced.

### Aligned with the IRIS evidence contract (D82)

Release governance is its own product, IRIS, and producers publish to it only through `iris-evidence/v1` (`docs/release-governance.md`). The run event and manifest fields are chosen so that LUMEN emits one record that serves both PRISM's run control and IRIS, with no translation table in between:

| `iris-evidence/v1` | Comes from |
| --- | --- |
| `run.event` | `item.started`, `item.layer_completed` and `item.finished`: run ID, group run ID, adapter and unit, status, rows per layer, duration |
| `check.result` | `item.control_result`: control ID, criterion, state, expected and actual, attempt, start and end, link to the run |
| Envelope `subject.digest` | Envelope `spec_digest` (the digest PRISM put on the request) |
| Envelope `producer` | `lumen` with the runtime release; the adapter and its version go in the check's `version` |
| Envelope `environment` | Envelope `environment` |
| `parameters` (fingerprint) | Hash of the request's `settings` |
| `fixture` | `inputs` (synthetic fixtures name their version and seed) |

When IRIS is configured, LUMEN publishes these for every run (IRIS watches the post-deploy verification window from `run.event`); when it is not, nothing changes for PRISM.

States follow the contract. A control result is `passed`, `failed` or `not_applicable`. Item statuses map as:

| Item status | `iris-evidence/v1` state |
| --- | --- |
| `succeeded` | `passed` |
| `failed` (a fail control, an error, a timeout) | `failed` |
| `skipped` (file already loaded, nothing new) | `not_applicable`, with the reason |
| `lost` (no final event, no manifest) | Nothing is sent; IRIS derives `evidence_missing` from its policy |

`evidence_missing`, `stale` and `approved_exception` are IRIS's to derive or grant; LUMEN and PRISM never send them.

### Adapters

An adapter is one execution technology. Each implements the same small interface and ships its own infrastructure template:

```text
capabilities() -> connectors, load patterns, kinds, contract majors, limits (bytes, rows, minutes, concurrency)
plan(request)  -> what would run, estimated size and duration; no data written (used by the UI and by pre-release checks)
submit(request) -> execution id
status(execution id) -> running | finished | failed, with the manifest location
cancel(execution id)
```

| Adapter | Technology | Typical sources | Notes |
| --- | --- | --- | --- |
| `local_pyiceberg` | In-process Python, PyIceberg (today's local engine) | All file, CDC and JDBC sources, small | Demo, tests, laptops. Stays in PRISM for the demo. |
| `local_spark` | PySpark local (today's Spark engine, D64) | All | Developer check of the Spark path. |
| `lambda_pyiceberg` | Lambda container image with PyIceberg and PyArrow | Small CDC and file batches, Salesforce Bulk API extracts | Up to 10,240 MB memory and 10,240 MB of `/tmp`, and a 30-minute timeout per the Lambda quotas page (checked 2026-12-04). PyIceberg row-level deletes rewrite data files (copy-on-write; merge-on-read deletes are an open request, iceberg-python issue 3618), so it suits small target tables; the routing limits below include the target table size. |
| `glue_spark` | AWS Glue job running the generic Spark entry point | JDBC extracts, large files, large CDC, large Bulk API | New links default to Glue 6.1 (Spark 4.1.3, Python 3.14, Iceberg 1.11.0, Graviton workers, D135); links on Glue 5.1 (Spark 3.5.6, Python 3.11, Iceberg 1.10) keep it. The load patterns use plain DataFrames and `MERGE INTO`, which work on both (D63). Billed per second with a 1-minute minimum per run, which is why run groups exist. |
| `emr_serverless_spark` | EMR Serverless application, same entry point | Salesforce Pub/Sub API and Kafka (streaming), very large or long runs, a newer Spark | A streaming item is a long-running execution that emits `item.layer_completed` per micro-batch. |
| `appflow` | Amazon AppFlow flow, defined as `AWS::AppFlow::Flow` in CloudFormation | Salesforce through AppFlow | The adapter deploys or updates the flow from the spec (a CloudFormation change set, reviewed as a release in IRIS, D82), starts it, waits for its files in landing, then hands the load from landing onward to `lambda_pyiceberg` or `glue_spark` as a follow-on item in the same request. D112 replaces this: the flow is a resource of the object's stack and runs on AppFlow's schedule, and a finished run starts the split load (`docs/salesforce-appflow.md`). |

The Spark adapters share one entry point and one implementation of each load pattern. The target technologies map directly: small CDC files on Lambda with PyIceberg, Salesforce AppFlow through CloudFormation, the Bulk API on Lambda, the Pub/Sub API on Spark, and JDBC or large loads on Glue or EMR Serverless.

**Capabilities in PRISM (D90).** `capabilities()` is also published, per LUMEN release, as the static manifest `lumen-release.json`; PRISM reads it instead of hard-coding the adapter list, filters routing rules with it and checks specs against it at Publish (`docs/lumen-capability-catalogue.md`).

**Versioning.** Adapters follow semantic versions. A runtime release is a manifest (`runtime-release.yaml`) listing each adapter's version and image or bundle digest; each environment pins one runtime release. Changing it is a LUMEN code release governed in IRIS (D82), with its own checks: the conformance suite plus a bounded run of each changed adapter. Every run records the runtime release, adapter and version (the `runner_version` column of D63 today).

**Conformance suite.** In the runtime repository: the synthetic fixtures PRISM uses (Adyen settlement, APS full extracts, FIN Qlik CDC), each run through every adapter that claims the source type, comparing the final tables and the events (ignoring times and ids). Same idea as the D64 test that compares the two local engines.

## Small or big: the size class

Every spec has a **size class**, stored in the object registry per environment and shown on the object page with the numbers behind it. Routing and run groups use the class, so the thresholds live in one place.

| Class | Meaning | Where it runs |
| --- | --- | --- |
| `small` | Fits comfortably in a Lambda | `lambda_pyiceberg`, or a shared Spark unit inside a run group |
| `medium` | Too big for Lambda, small for Spark | The domain's shared small Spark unit; can be grouped |
| `large` | Needs its own Spark execution | The domain's large Spark unit (or EMR Serverless); never grouped |
| `isolated` | Pinned by the owner: heavy, critical or sensitive | Its own execution, optionally its own unit; never grouped |

**Before the first run** the class comes from onboarding, which already profiles the source:

| Source type | Estimate |
| --- | --- |
| File based, CDC files | The sample file's size and rows, times the expected files per run (asked in the wizard, default 1) |
| JDBC | The table's row count and average row size, from database statistics or a `COUNT(*)` at import (the table import already lists tables) |
| Salesforce Bulk API, AppFlow | The object's record count from the API |
| Kafka, Salesforce Pub/Sub API | Streaming: the class sets the cluster size, from the expected events per second asked in the wizard |

The first estimate is marked "estimated" in the UI until there is history.

**After that** the class comes from run control. Over the last 14 successful runs PRISM takes the 90th percentile (not the median, because a timeout happens on the big days) of: input bytes, `rows_in`, the target table's `total_rows` (a MERGE reads the target as well as the batch) and the run's duration on its engine. Each class has limits per engine in config:

```yaml
runtime:
  size_classes:
    small:                # Lambda-safe: a third of the Lambda limits, so a big day still fits
      max_input_mb: 256
      max_rows_in: 2000000
      max_target_rows: 5000000
      max_minutes: 10     # the Lambda timeout is 30 minutes (Lambda quotas page, checked 2026-12-04)
    medium:               # one small Spark execution
      max_input_mb: 5000
      max_rows_in: 50000000
      max_minutes: 20
    large: {}             # anything bigger
  reclassify:
    promote_after_runs: 3     # consecutive runs over the class's limits
    demote_after_runs: 10     # consecutive runs under half of the lower class's limits
```

- **No silent moves.** When a spec crosses its limits for `promote_after_runs` runs in a row, the object page and the domain's run groups tab show "paninfo has outgrown small: p90 4.1M rows" with a one-click "Move to medium" for the owner (an operational change; IRIS would class it as standard). Demotion is suggested the same way. The gap between the promote and demote limits stops a spec flapping between classes.
- **Safety on the day.** If one run's input is far over its class at dispatch (for example a backlog of CDC files), that run alone goes to the next engine up and is recorded as `upsized` with the reason. The class does not change.
- **Owners can pin** a spec to a class or to `isolated`, with a reason. A pinned spec gets no suggestions.

## Deployment units: one codebase, separate runners per domain (D81)

A single deployed runner for every domain would put every domain's data behind one IAM role, one concurrency limit and one release, so one domain's bad day or bad release becomes everyone's. The runner stays one codebase and one runtime release, but it is deployed as several **units**. A unit is one deployed job definition (a Glue job, a Lambda function, an EMR Serverless application) with its own:

- **IAM role**, scoped to that domain's catalog databases, lake prefixes and source secrets;
- **sizing** (worker type and count, Lambda memory) and **concurrency limit** (Glue maximum concurrent runs, Lambda reserved concurrency), so one domain cannot starve another;
- **cost allocation tags** (`domain`, `source_system`, `unit`), so cost per domain needs no apportioning across domains;
- **alarms and dashboards**;
- **runtime release pin**, so a new release can go to one unit first (a canary) and roll out unit by unit.

Options compared:

| | One runner for all | Per domain (recommended default) | Per source system | Per spec |
| --- | --- | --- | --- | --- |
| Blast radius of a bad release or role | Every domain | One domain | One source system | One spec |
| IAM scope | Everything | One domain's data | One system's data and secrets | One table |
| Deployments to patch | 1 per engine | Domains × engines × sizes (tens) | Systems × engines × sizes (can be hundreds) | Hundreds to thousands |
| Noisy neighbours | Across the whole platform | Within a domain | Within a system | None |
| Run groups | Possible across domains | Within a domain | Within a system | Impossible |
| Idle or underused units | None | Few | Many small systems with one daily run | Most |

**Recommendation.** The default unit is **domain × engine × size**, for example `finance-accounting-lambda`, `finance-accounting-spark-small`, `finance-accounting-spark-large`. A source system gets its own units when it is heavy (many tables or large volumes), needs its own network path (a JDBC source reached through its own VPC connection), holds data more sensitive than the rest of the domain, or has its own operating hours. Per-spec deployment is never used; `isolated` specs run alone on their domain's large unit.

Units are listed in config and deployed by the runtime's infrastructure code from that list (one stack per unit), so adding a domain is a config change and a deploy, not new code:

```yaml
runtime:
  release: "2027.01.1"            # default runtime release; a unit can pin another
  units:
    - {name: finance-accounting-lambda,       domain: finance_accounting, adapter: lambda_pyiceberg, memory_mb: 4096, reserved_concurrency: 20}
    - {name: finance-accounting-spark-small,  domain: finance_accounting, adapter: glue_spark, workers: 2,  max_concurrent_runs: 5}
    - {name: finance-accounting-spark-large,  domain: finance_accounting, adapter: glue_spark, workers: 10, max_concurrent_runs: 2}
    - {name: finance-accounting-aps-spark,    domain: finance_accounting, system: aps, adapter: glue_spark, workers: 4, max_concurrent_runs: 3, connection_env: RUNTIME_APS_CONNECTION}
    - {name: finance-accounting-sfdc-stream,  domain: finance_accounting, system: crm, adapter: emr_serverless_spark, mode: streaming}
```

## Choosing the engine and the unit

The spec never names an engine, so the same spec runs on a laptop and in AWS (CLAUDE.md engine rule). Each run is routed in two steps, both from `config.yaml`, per environment:

1. **Adapter**, from the source type, the Salesforce API and the size class:

```yaml
runtime:
  routing:                       # first match wins
    - {match: {connector: salesforce, api: appflow},    adapter: appflow, then: {small: lambda_pyiceberg, default: glue_spark}}
    - {match: {connector: salesforce, api: pubsub_api}, adapter: emr_serverless_spark, mode: streaming}
    - {match: {connector: kafka},                       adapter: emr_serverless_spark, mode: streaming}
    - {match: {size_class: small, connector: [file_csv, cdc, salesforce]}, adapter: lambda_pyiceberg}
    - {match: {connector: jdbc},                        adapter: glue_spark}   # JDBC needs the network path and drivers
  default: glue_spark
```

Rules whose adapter the pinned LUMEN release lacks, or that does not support the spec's source type and load pattern, are skipped and the reason records it; each runner's `limits` in the release manifest are ceilings for the size class limits (D90, `docs/lumen-capability-catalogue.md`).

2. **Unit**, the most specific match on domain, source system, adapter and size: a source system's own unit wins over the domain's, and `large` and `isolated` specs go to the large unit.

- **Overrides.** An operator can pin an object to a unit in the object registry (an operational setting per environment, not a spec field). The spec may carry hints that do not name a technology: `runtime.size_class` (an owner pin, see above) and `runtime.isolated: true`.
- **Recorded reason.** Each run stores the adapter, the unit and why, for example `cdc, small (p90 12 MB, 40k target rows) -> lambda_pyiceberg -> finance-accounting-lambda`. The UI shows it on the run.
- **Fallback.** An item that fails on `lambda_pyiceberg` with a timeout or out-of-memory is retried once on the domain's small Spark unit (attempt 2) and counts towards a promotion suggestion. Any other failure is not retried automatically.
- **Engine per object or run group (D103).** CDC objects and run groups can choose Lambda, the Lambda and Spark split, Glue or EMR Serverless as a runtime setting written to the job config; a run group has one engine, and a mix of engines is a workflow (`docs/engine-choice-and-athena-steps.md`).
- **Run now** keeps an Engine choice: "Auto (routing)" by default, or any adapter available in this environment. Locally that is `local_pyiceberg` and `local_spark`, as today; units are an AWS concern.

## Run groups

### What a group is

A run group is a named set of small specs, picked by a person in the UI, that run together in one execution. It is how a person clubs small specs to avoid paying a per-run minimum and start-up time for each. The person decides the membership; PRISM only checks it and can suggest candidates.

- **The group is the unit that is triggered.** While a spec is in a group, it runs when the group runs: on the group's schedule, when every member's input has arrived (`trigger: on_inputs`, with a wait limit after which the members that are ready run), or from "Run group now". All members of one execution share its business date. The group's schedule is optional; a group with no schedule runs on its inputs or by hand.
- An object is in at most one group per environment. Objects not in a group run alone, as today. Removing a spec from a group gives it back its own schedule.
- **Only small specs.** Members must be `small` or `medium`. Core refuses a `large` or `isolated` spec, and warns when a member's freshness tier or schedule in its own spec is tighter than the group's trigger, because the group would make it late.
- A group belongs to one domain and is usually one source system (APS's 69 small tables), but may span systems in the domain.
- A group runs on one deployment unit, normally a Spark one (Glue's 1-minute minimum and start-up time are what grouping saves; Lambda items already start fast and bill per millisecond, so they rarely need a group). All members must resolve to that unit, so a group stays inside one domain, or one source system where the system has its own unit.
- A group is a small YAML document under `specs/<domain>/run_groups/<name>.yaml`, edited in the UI like a spec and approved and published like one (D82), so it reaches IRIS as a `change.proposed` with item kind `run group`: adding or removing members changes when those specs run, so it is reviewed; it is a standard-tier change unless a member is on a critical data flow.

```yaml
name: aps_daily_small
domain: finance_accounting
description: Small APS reference tables loaded together after the nightly extract
trigger: schedule                 # schedule | on_inputs | manual
schedule: "cron(0 6 * * ? *)"     # optional; only with trigger: schedule
unit: finance-accounting-spark-small
max_parallel: 4                 # members processed at once inside the execution
failure_policy: continue        # continue | stop_dependents
member_timeout_minutes: 20
budget: {max_members: 40, max_minutes: 45}
members:
  - aps.paninfo
  - aps.onetimetransaction
  - aps.merchant_category
  - {object: aps.terminal, after: [aps.merchant_category]}
owner: finance_data_engineering
notifications:
  - {on: [partial, failed], channel: finance_data_oncall}
```

### Keeping each spec separate inside a grouped run

| Concern | How it stays per spec |
| --- | --- |
| Status | Each member has its own `run_control` row and `run_id`, with `group_run_id` set. The group's status is a roll-up: `succeeded` (all), `partial` (some failed), `failed` (all failed, or the execution died). |
| Isolation of failures | Each member runs inside its own guard. A failed control or an exception marks that member failed and the others continue (`failure_policy: continue`), or only its dependants are skipped (`stop_dependents`). |
| Timeouts | Each member has a timeout. On Spark the runtime tags the member's jobs with a job group named after its `run_id` (`setJobGroup`) and cancels just that group when it overruns. |
| Errors | The member's `item.finished` carries its error class and message; the object page shows it as today. |
| Counts and controls | `table_audit` and `control_result` rows carry the member's `run_id`, unchanged from D63. |
| Logs | Every log line is structured (JSON) with `run_id` and `object_key`, so CloudWatch Logs Insights or the UI's log window filters one member out of the group's log stream. |
| Metrics | The runtime publishes per-member metrics (CloudWatch embedded metric format) with `object_key`, `domain` and `adapter` as dimensions: rows in, inserted, updated, closed, duration, status. Alarms and dashboards work per spec, not per job. |
| Cost | The execution's cost (DPU-seconds) is shared among members by their share of Spark task time, so cost per object and per domain still adds up. |
| SLA | Checked per member against its spec's freshness, never per group. A slow neighbour that delays a member shows up as that member being late. |
| Notifications | Each member's own spec channels for its failures; the group owner gets one digest for `partial` or `failed`. |
| Lineage | Unchanged: lineage is per object and model, from the specs. |

**Inside the execution (Spark).** One Spark session, one thread per member up to `max_parallel`, each in its own FAIR scheduler pool so a big member cannot starve the rest. Members with `after` wait for those members to succeed. Small JDBC extracts mostly wait on the database, so running a few in parallel shortens the group without a bigger cluster.

**When the whole execution fails** (driver out of memory, Glue job killed): members that already sent `item.finished` keep their result and their advanced state. Every other member is marked `failed` with reason `group_aborted`, and the retry runs those members, individually or as a smaller group, by the group's retry setting. Idempotent MERGEs make the retry safe.

**Oversized members.** At dispatch, a member whose input that day is far over its class runs alone on the next unit up, recorded as `split_out` with the reason. A member promoted to `large` leaves the group only when its owner accepts the suggestion; until then it is split out on each run where it is too big. The group does not grow its cluster for one member.

### Tables

| Table | Columns |
| --- | --- |
| `run_group` | group_id, name, domain, environment, trigger, schedule, unit, max_parallel, failure_policy, member_timeout_minutes, budget, owner, enabled, active_version |
| `run_group_member` | group_id, object_id, position, after (object ids), added_in_version |
| `group_run` | group_run_id, group_id, request_id, etl_business_date, adapter and version, execution_id, status, started_at, finished_at, members_total, members_succeeded, members_failed, members_split_out, cost |
| `run_control` (existing) | adds `group_run_id`, `request_id`, `adapter`, `unit`, `size_class`, `engine_reason` |
| `object_registry` (existing) | adds `size_class`, `size_class_source` (`estimated`, `measured`, `pinned`), `size_stats` (the p90 figures), `pinned_unit` |

### The UI

- **Club objects from a list.** On a source system's object list, select several objects and choose "Add to run group…": pick an existing group or create one. This is the main gesture.
- **Run groups tab** on the domain and source system pages: name, trigger, adapter, members, estimated size and duration against the budget, last run (for example "38 of 40 succeeded"), and the estimated saving (runs avoided per day, minutes of minimum billing saved).
- **Group editor** (a wizard like New domain): 1 Name and trigger; 2 Members (the specs the person picks), a table with each object's connector, size class and the figures behind it, routed unit and current group; `large` and `isolated` specs cannot be ticked, and objects already in a group are marked; 3 Settings: parallelism, failure policy, member timeout, budget; 4 Review: the plan from `plan()` (estimated duration against the budget, members that would split out) and the cost comparison. Save makes a draft; approve and publish as for specs.
- **Suggest groups.** A rule-based helper lists small specs that are not in a group yet and proposes groupings, by source system and similar run times, packed into the budget by their recent durations. An agent can propose the same later; a person always accepts.
- **Group run page.** Header: group, business date, adapter, execution link, duration, cost, roll-up status. Body: one row per member with status, counts, controls passed and failed, duration, the error and a log link filtered to that member, and a timeline of members across the execution. Actions: "Rerun failed members", and "Rerun" on a single member.
- **Object page.** A run that belonged to a group shows a "Group: aps_daily_small" badge that links to the group run. Everything else is unchanged. Run now on a grouped object runs it alone (run type `manual`); "Run group now" is on the group.

### What is built (D91)

Run groups are built in PRISM: the spec and its checks, the UI above (a Run groups page per domain rather than tabs), Run group now on the local engines, and publishing to the domain repository (`docs/domain-repo-publish.md`, section "Run groups"). What differs from the design above:

- **No `unit` field yet.** A group always runs on `glue_spark`; a unit comes with per-domain units (D81).
- **`failure_policy` adds `stop_all`** (nothing new starts once a member fails), and **`job_fails_on`** (`partial` or `failed`) says when the execution's exit status is a failure.
- **Locally, members run one at a time** in run order inside one engine session; `max_parallel`, FAIR pools, member timeouts and `group_aborted` are LUMEN's. Each member's run is an ordinary ledger run, and the group run is a `prism-group-run/v1` record: group run id, business date, engine, run type (`manual`, `reprocess`, `rerun_failed`), one entry per member (status `succeeded`, `skipped`, `no_input`, `failed`, `skipped_dependency`, `not_started` or `not_runnable_locally`, with input, counts, minutes, message and batch ids), the roll-up and the job result.
- **Membership**: batch sources only (not Kafka, the Salesforce Pub/Sub API or AppFlow), not `large` (estimated from datalake rows against `runtime.size_classes` until LUMEN measures), one enabled group per object. Renaming or deleting a member is refused until it leaves the group.
- **Not built yet**: suggested groups, `split_out`, notifications, cost sharing and the `run_group` and `group_run` tables; they need LUMEN's run events and measurements.

## Dispatch in AWS

```text
PRISM (schedule, file arrival, Run now)
  -> resolve members, route each, build request(s), write request JSON to the run store
  -> start the runtime's dispatch state machine with the request location
       -> Glue StartJobRun (.sync) | Lambda invoke | AppFlow StartFlow then a load item | EMR Serverless StartJobRun
  <- events to an event bus -> queue -> PRISM ingest worker -> run control tables
  <- result manifest in the run store -> PRISM reconciles the request
```

The dispatch state machine belongs to the runtime; whether it is Step Functions or the organisation's existing Airflow stays the open decision from D47. Locally, PRISM calls the local adapters through the same `submit()` interface and receives events through an in-process callback, so the local path and the cloud path use the same contract.

## Migration of the in-repo Spark runner

The local engine stays the default and the demo keeps working at every step.

1. **Draw the line inside PRISM (one PR).** Add the contract models (run request, run event, result manifest) in `prism/core`, generated JSON Schemas, and wrap today's two engines as the `local_pyiceberg` and `local_spark` adapters. Core builds a request for every run (a single item for now) and writes `run_control`, `table_audit`, `control_result` and `load_state` from the events, instead of the engines writing `run_control.db` directly (a change to D64). Tests: both adapters produce identical tables and identical events (ignoring times and ids) for the existing fixtures.
2. **Move Spark out to LUMEN.** The LUMEN repository exists (README only); it stays company-free with its own scrub check. It takes the contract package, the Spark adapter (`prism/engine/spark_iceberg.py`, the load patterns and controls), the Spark side of models (D66: the sqlglot transpile and Spark execution), `scripts/setup-spark.ps1`, `scripts/spark-env.ps1`, `tools/hadoop` and `docs/spark-local-setup.md`, with the conformance suite. PRISM keeps `local_pyiceberg` in process and runs `local_spark` through the runtime's command line, `lumen run --request request.json --events events.jsonl`, installed as an optional extra; that is exactly what the Glue entry point does in AWS. PRISM's `.[spark]` extra is replaced by the LUMEN package.
3. **AWS adapters and units.** `glue_spark` and `lambda_pyiceberg` first (they cover JDBC, files and CDC), deployed as the first domain's units from the `units` list, with size classes computed from run control, the dispatch state machine and the event bus; then `appflow`, the Bulk API on Lambda, and `emr_serverless_spark` for Pub/Sub and Kafka. Each lands with conformance results published to IRIS as `check.result` evidence.
4. **Run groups.** The group spec, tables, editor, group run page and the Spark adapter's multi-item execution. This can start after step 1 on the local adapters (a local group runs its members in one process), so the UI can be shown before AWS exists.
5. **Decide on the local engine.** Either it stays in PRISM as the demo engine, or it moves to the runtime too and PRISM depends only on the contract package. Decide once steps 2 and 3 have run for a while.

What changes in existing decisions: D64 (engines write run control directly) becomes "the runtime emits events, PRISM writes run control"; D47 and D63 (one generic runner) become one generic entry point per adapter; the CLAUDE.md architecture line ("all logic lives in `prism/core` and `prism/connectors`") and engine line need updating when step 2 lands, which is the person's call.

## Open questions

- Event transport in AWS: an event bus with a queue, a queue alone, or an HTTPS callback to the API (shared with the IRIS transport question in D82).
- Step Functions or the existing Airflow for dispatch (open since D47).
- Salesforce Pub/Sub API: a Spark streaming job on EMR Serverless (as proposed) or a small always-on container subscriber that writes micro-batches to landing; the always-on cost of a streaming Spark job decides it. Decided in D107: a container subscriber on ECS Fargate (`docs/salesforce-ingestion.md`).
- The size class limits: set them from measurements on the synthetic fixtures scaled up, then from the first weeks of real runs.
- Whether the organisation already has one AWS account per domain; if so, a domain's units go in its account and the IAM boundary is the account.
- Design-time source operations (test connection, list JDBC tables, profile a sample) run in PRISM today. In an organisation where the control plane cannot reach source databases, they become runtime request kinds (`discover`, `profile`). Decide when the network layout is known.
- Whether a run group may span domains (proposed: no).
