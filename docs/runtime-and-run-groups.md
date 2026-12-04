# A separate runtime, and run groups (D79, D80)

Status: design only. Nothing here is built yet. It changes where the Spark runner of D64 lives and how runs are dispatched; it does not change the spec.

## The short answer

- **PRISM becomes the control plane; a separate project becomes the runtime.** PRISM keeps the specs, the UI, approvals and releases, the object registry, run control, SLAs and lineage. The runtime (working name `prism-runtime`, its own repository) executes runs on whichever technology suits the source: Lambda with PyIceberg, Glue or EMR Serverless Spark, AppFlow provisioned through CloudFormation, and the local engines for development.
- **They talk through a versioned contract, not shared code.** PRISM sends a *run request* (JSON); the runtime sends back *run events* and a final *result manifest*. PRISM writes its run control tables from those; the runtime never writes PRISM's database.
- **One generic job per adapter and size, never one job per spec.** A Glue job definition such as `runtime-spark-small` runs whatever specs its request names. Tracking is per spec because every spec in a request gets its own `run_id`, status, counts, controls, logs and metrics.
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
| Specs, drafts, approvals, releases (D78) | Owns | Reads the released spec by digest |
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
  "adapter": {"id": "glue_spark", "version": "1.4", "profile": "small"},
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

- **The spec travels by reference and digest.** The runtime fetches the spec and refuses to run if its digest differs. That is the "the released artefact is the one that was tested" control of D78, enforced where the data is written.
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

### Aligned with the release governance evidence (D78)

The event and manifest fields are chosen so that a control result can go straight into the evidence log of `docs/release-governance.md` with no translation. When a run is evidence (a preprod verification, a shadow run, a post-deploy check, profile 3 runners), PRISM writes the `item.control_result` events as `check_result` rows.

| Evidence field (D78) | Comes from |
| --- | --- |
| Control id and criterion | `item.control_result.control_id`, `criterion` |
| Package digest | Envelope `spec_digest` (and the release package digest PRISM put on the request) |
| Check and runner version | Envelope `adapter` and version, plus the runtime release version in the manifest |
| Environment, parameter fingerprint | Envelope `environment`; hash of the request's `settings` |
| Fixture version and seed | `inputs` (synthetic fixtures name their version and seed) |
| Expected and actual values | `expected`, `actual` |
| Start and end time | `item.started`, `item.finished` |
| Link to the run and its logs | `execution_id` and the log location in the manifest |
| Result state | `state`, using the D78 states |

A control result uses the D78 states directly: `passed`, `failed`, `not_applicable`. The run statuses map onto them for item-level evidence:

| Run status | D78 result state |
| --- | --- |
| `succeeded` | Passed |
| `failed` (a fail control, an error, a timeout) | Failed |
| `skipped` (file already loaded, nothing new) | Not applicable, with the reason |
| `lost` (no final event, no manifest) | Evidence missing |

Deferred, Approved exception and Stale stay PRISM decisions; the runtime never sets them.

### Adapters

An adapter is one execution technology. Each implements the same small interface and ships its own infrastructure template:

```text
capabilities() -> connectors, load patterns, kinds, contract majors, limits (bytes, rows, minutes, concurrency)
plan(request)  -> what would run, estimated size and duration; no data written (used by the UI and by profile 3)
submit(request) -> execution id
status(execution id) -> running | finished | failed, with the manifest location
cancel(execution id)
```

| Adapter | Technology | Typical sources | Notes |
| --- | --- | --- | --- |
| `local_pyiceberg` | In-process Python, PyIceberg (today's local engine) | All file, CDC and JDBC sources, small | Demo, tests, laptops. Stays in PRISM for the demo. |
| `local_spark` | PySpark local (today's Spark engine, D64) | All | Developer check of the Spark path. |
| `lambda_pyiceberg` | Lambda container image with PyIceberg and PyArrow | Small CDC and file batches, Salesforce Bulk API extracts | Up to 10,240 MB memory and 10,240 MB of `/tmp`, and a 30-minute timeout per the Lambda quotas page (checked 2026-12-04). PyIceberg row-level deletes rewrite data files (copy-on-write; merge-on-read deletes are an open request, iceberg-python issue 3618), so it suits small target tables; the routing limits below include the target table size. |
| `glue_spark` | AWS Glue job running the generic Spark entry point | JDBC extracts, large files, large CDC, large Bulk API | Glue 5.1 ships Spark 3.5.6, Python 3.11 and Iceberg 1.10; the load patterns use plain DataFrames and `MERGE INTO`, which work there (D63). Billed per second with a 1-minute minimum per run, which is why run groups exist. |
| `emr_serverless_spark` | EMR Serverless application, same entry point | Salesforce Pub/Sub API and Kafka (streaming), very large or long runs, a newer Spark | A streaming item is a long-running execution that emits `item.layer_completed` per micro-batch. |
| `appflow` | Amazon AppFlow flow, defined as `AWS::AppFlow::Flow` in CloudFormation | Salesforce through AppFlow | The adapter deploys or updates the flow from the spec (a CloudFormation change set, reviewed under D78 profile 3), starts it, waits for its files in landing, then hands the load from landing onward to `lambda_pyiceberg` or `glue_spark` as a follow-on item in the same request. |

The Spark adapters share one entry point and one implementation of each load pattern. The person's examples map directly: small CDC files on Lambda with PyIceberg, Salesforce AppFlow through CloudFormation, the Bulk API on Lambda, the Pub/Sub API on Spark, and JDBC or large loads on Glue or EMR Serverless.

**Versioning.** Adapters follow semantic versions. A runtime release is a manifest (`runtime-release.yaml`) listing each adapter's version and image or bundle digest; each environment pins one runtime release. Changing it is a code release under D78 (its own validation profile: the conformance suite plus a bounded run of each changed adapter). Every run records the runtime release, adapter and version (the `runner_version` column of D63 today).

**Conformance suite.** In the runtime repository: the synthetic fixtures PRISM uses (Adyen settlement, APS full extracts, FIN Qlik CDC), each run through every adapter that claims the source type, comparing the final tables and the events (ignoring times and ids). Same idea as the D64 test that compares the two local engines.

## Choosing the engine

The spec never names an engine, so the same spec runs on a laptop and in AWS (CLAUDE.md engine rule). The choice is made per run by routing rules in `config.yaml`, per environment:

```yaml
runtime:
  release: "2027.01.1"
  routing:                       # first match wins
    - match: {connector: salesforce, api: appflow}
      adapter: appflow
      then: lambda_pyiceberg     # load from landing onward
    - match: {connector: salesforce, api: pubsub_api}
      adapter: emr_serverless_spark
      mode: streaming
    - match: {connector: kafka}
      adapter: emr_serverless_spark
      mode: streaming
    - match: {connector: salesforce, api: bulk_api}
      adapter: lambda_pyiceberg
      when: {max_input_mb: 512, max_target_rows: 5000000}
      else: glue_spark
    - match: {connector: cdc}
      adapter: lambda_pyiceberg
      when: {max_input_mb: 256, max_target_rows: 5000000}
      else: glue_spark
    - match: {connector: file_csv}
      adapter: lambda_pyiceberg
      when: {max_input_mb: 256, max_target_rows: 5000000}
      else: glue_spark
    - match: {connector: jdbc}
      adapter: glue_spark
      profile: {small: {max_rows: 1000000}, large: {}}
  default: glue_spark
```

- **Size estimate.** Files: the bytes in landing at dispatch time. JDBC and the Bulk API: the last run's `rows_in` from `table_audit`, or a `COUNT(*)` at extract time for the first run. Target size: the last `total_rows` of the datalake table, because a MERGE reads the target as well as the batch.
- **Overrides.** An operator can pin an object to an adapter in the object registry (an operational setting per environment, not a spec field). The spec may carry hints that do not name a technology: `runtime.size_class` (`small`, `large`) and `runtime.isolated: true` for a heavy or critical object that must never share an execution.
- **Recorded reason.** Each run stores the adapter and why, for example `cdc, 12 MB <= 256 MB, target 40k rows -> lambda_pyiceberg`. The UI shows it on the run.
- **Fallback.** An item that fails on `lambda_pyiceberg` with a timeout or out-of-memory is retried once on the rule's `else` adapter (attempt 2). Any other failure is not retried automatically.
- **Run now** keeps an Engine choice: "Auto (routing)" by default, or any adapter available in this environment. Locally that is `local_pyiceberg` and `local_spark`, as today.

## Run groups

### What a group is

A run group is a named set of small specs, picked by a person in the UI, that run together in one execution. It is how a person clubs small specs to avoid paying a per-run minimum and start-up time for each. The person decides the membership; PRISM only checks it and can suggest candidates.

- **The group is the unit that is triggered.** While a spec is in a group, it runs when the group runs: on the group's schedule, when every member's input has arrived (`trigger: on_inputs`, with a wait limit after which the members that are ready run), or from "Run group now". All members of one execution share its business date. The group's schedule is optional; a group with no schedule runs on its inputs or by hand.
- An object is in at most one group per environment. Objects not in a group run alone, as today. Removing a spec from a group gives it back its own schedule.
- **Only small specs.** Core refuses a member whose recent size routes it to a bigger adapter or profile than the group's, and warns when a member's freshness tier or schedule in its own spec is tighter than the group's trigger, because the group would make it late.
- A group belongs to one domain and is usually one source system (APS's 69 small tables), but may span systems in the domain.
- A group has a target adapter (normally a Spark one: Glue's 1-minute minimum and start-up time are what grouping saves; Lambda items already start fast and bill per millisecond, so they rarely need a group).
- A group is a small YAML document under `specs/<domain>/run_groups/<name>.yaml`, edited in the UI like a spec and released like one (D78): adding or removing members changes when those specs run, so it is reviewed; it is a standard-tier change unless a member is on a critical data flow.

```yaml
name: aps_daily_small
domain: finance_accounting
description: Small APS reference tables loaded together after the nightly extract
trigger: schedule                 # schedule | on_inputs | manual
schedule: "cron(0 6 * * ? *)"     # optional; only with trigger: schedule
adapter: glue_spark
profile: small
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

**Oversized members.** At dispatch, a member whose size estimate exceeds the group's adapter or profile limits runs alone that day on the adapter its routing rule picks, recorded as `split_out` with the reason. The group does not grow its cluster for one member.

### Tables

| Table | Columns |
| --- | --- |
| `run_group` | group_id, name, domain, environment, schedule, adapter, profile, max_parallel, failure_policy, member_timeout_minutes, budget, owner, enabled, active_version |
| `run_group_member` | group_id, object_id, position, after (object ids), added_in_version |
| `group_run` | group_run_id, group_id, request_id, etl_business_date, adapter and version, execution_id, status, started_at, finished_at, members_total, members_succeeded, members_failed, members_split_out, cost |
| `run_control` (existing) | adds `group_run_id`, `request_id`, `adapter`, `engine_reason` |

### The UI

- **Club objects from a list.** On a source system's object list, select several objects and choose "Add to run group…": pick an existing group or create one. This is the main gesture.
- **Run groups tab** on the domain and source system pages: name, trigger, adapter, members, estimated size and duration against the budget, last run (for example "38 of 40 succeeded"), and the estimated saving (runs avoided per day, minutes of minimum billing saved).
- **Group editor** (a wizard like New domain): 1 Name and trigger; 2 Members (the specs the person picks), a table with each object's connector, last rows in, routed adapter and current group, with warnings for objects that route to a bigger adapter or already belong to a group; 3 Settings: parallelism, failure policy, member timeout, budget; 4 Review: the plan from `plan()` (estimated duration against the budget, members that would split out) and the cost comparison. Save makes a draft; approve and publish as for specs.
- **Suggest groups.** A rule-based helper lists small specs that are not in a group yet and proposes groupings, by source system and similar run times, packed into the budget by their recent durations. An agent can propose the same later; a person always accepts.
- **Group run page.** Header: group, business date, adapter, execution link, duration, cost, roll-up status. Body: one row per member with status, counts, controls passed and failed, duration, the error and a log link filtered to that member, and a timeline of members across the execution. Actions: "Rerun failed members", and "Rerun" on a single member.
- **Object page.** A run that belonged to a group shows a "Group: aps_daily_small" badge that links to the group run. Everything else is unchanged. Run now on a grouped object runs it alone (run type `manual`); "Run group now" is on the group.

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
2. **Create the runtime repository and move Spark out.** New private repository, company-free with its own scrub check. It takes the contract package, the Spark adapter (`prism/engine/spark_iceberg.py`, the load patterns and controls), the Spark side of models (D66: the sqlglot transpile and Spark execution), `scripts/setup-spark.ps1`, `scripts/spark-env.ps1`, `tools/hadoop` and `docs/spark-local-setup.md`, with the conformance suite. PRISM keeps `local_pyiceberg` in process and runs `local_spark` through the runtime's command line, `runtime run --request request.json --events events.jsonl`, installed as an optional extra; that is exactly what the Glue entry point does in AWS. PRISM's `.[spark]` extra is replaced by the runtime package.
3. **AWS adapters.** `glue_spark` and `lambda_pyiceberg` first (they cover JDBC, files and CDC), with their infrastructure templates, the dispatch state machine and the event bus; then `appflow`, the Bulk API on Lambda, and `emr_serverless_spark` for Pub/Sub and Kafka. Each lands with conformance results and its D78 profile 3 check.
4. **Run groups.** The group spec, tables, editor, group run page and the Spark adapter's multi-item execution. This can start after step 1 on the local adapters (a local group runs its members in one process), so the UI can be shown before AWS exists.
5. **Decide on the local engine.** Either it stays in PRISM as the demo engine, or it moves to the runtime too and PRISM depends only on the contract package. Decide once steps 2 and 3 have run for a while.

What changes in existing decisions: D64 (engines write run control directly) becomes "the runtime emits events, PRISM writes run control"; D47 and D63 (one generic runner) become one generic entry point per adapter; the CLAUDE.md architecture line ("all logic lives in `prism/core` and `prism/connectors`") and engine line need updating when step 2 lands, which is the person's call.

## Open questions

- The runtime repository's name.
- Event transport in AWS: an event bus with a queue, a queue alone, or an HTTPS callback to the API.
- Step Functions or the existing Airflow for dispatch (open since D47).
- Salesforce Pub/Sub API: a Spark streaming job on EMR Serverless (as proposed) or a small always-on container subscriber that writes micro-batches to landing; the always-on cost of a streaming Spark job decides it.
- The Lambda routing limits (input size and target rows): set them from measurements on the synthetic fixtures scaled up.
- Design-time source operations (test connection, list JDBC tables, profile a sample) run in PRISM today. In an organisation where the control plane cannot reach source databases, they become runtime request kinds (`discover`, `profile`). Decide when the network layout is known.
- Whether a run group may span domains (proposed: no).
