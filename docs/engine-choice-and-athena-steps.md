# Engine choice, Athena steps and nested JSON feeds (D103)

Design only. Four questions, answered on top of the runtime split (D79 to D81), the capability catalogue (D90), run groups (D80, D91), master workflows (D94, D95), the Lambda and Glue split for Qlik CDC (D97) and AWS DMS CDC files (D98):

1. CDC loads (Qlik and DMS) run only on Lambda, EMR Serverless or Glue, chosen per object or per run group. How is that chosen, and how does it fit D97's size routing?
2. Must every member of a run group run on the same technology, or can a group mix them?
3. Some existing jobs send the heavy SQL to Athena, write the result to a scratch table, and then let Spark merge or overwrite the target. How is that declared?
4. One heavy feed comes from an external customer identity (MDM) tool as JSON, with very large records and a great many nested attributes. Parsing is the hard part, and today it is done with Athena plus Spark. How is that declared and scaled?

The rule stays the same: **PRISM authors, tests and publishes; LUMEN runs; Control-M (through `lumen-launch`, D95) schedules; IRIS gates every deployment.** Nothing here makes PRISM run anything in AWS.

## The short answer

1. **An Engine setting on the object and on the run group**, with these choices for CDC: Auto, Lambda, Lambda then Spark when heavy (D97's split, with Glue or EMR Serverless as the Spark side), Glue, and EMR Serverless. It is set in the Runtime panel of the object page, saved and approved with the spec draft, but written to the job config, not to the spec file, so the spec still runs unchanged on a laptop (D90). Auto keeps today's routing: CDC goes to the split once the job's LUMEN release can run it, else Glue. Every choice keeps D81's safety on the day: a batch too big for a Lambda is handed to Spark and the run says so.
2. **One engine per run group.** A group publishes as one job and runs in one engine session; that is what saves the start-up and the minimum billing. Members may mix source types (Qlik, DMS, files, JDBC) as long as they all run on the group's engine. A mix of engines is a **workflow** (D94) with one node per engine. The one combination allowed inside a group is fixed by the pattern, not chosen per member: each member's staging on its own Lambda as files arrive, and the group's datalake step on Spark.
3. **A declared step property, `compute: athena`**, on the steps of a multi-step model (D94). Athena runs those steps as `CREATE TABLE AS SELECT` (or `UNLOAD`) into a scratch table named by the run; Spark runs the rest and does the load (MERGE, overwrite, WAP) as for any model. `lumen-launch` runs the Athena phase from the scheduler host before it starts the Spark job, so no Spark workers sit idle while Athena works. Scratch tables are named by run, reused on a restart, dropped with their files after the publish, and swept by a retention job and a bucket lifecycle rule.
4. **A JSON source type with a declared flatten.** The feed lands raw (one row per entity with the JSON text, its key and a hash) in staging, unchanged entities are dropped by the hash before anything is parsed, and a `flatten` section declares which attribute paths become columns of the entity table and which nested arrays become child tables, with a rule for multi-valued attributes. LUMEN compiles the same declaration to Spark (one parse with a schema of only the declared paths) or to Athena SQL (the D103 Athena phase), and loads all the tables of one batch together. Attributes nobody declared are reported as drift, kept in the raw payload, and optionally kept in a long attribute table.

## 1. Choosing the engine for CDC loads

### The choices

| Engine (UI label) | Adapter (D79) | What runs where | When to pick it |
| --- | --- | --- | --- |
| **Auto** (default) | from `runtime.routing` | The routing rules decide per environment. For `cdc` today that is `lambda_glue_split` when the job's LUMEN release runs it (D97), else `glue_spark` | Almost always |
| **Lambda** | `lambda_pyiceberg` | Staging and datalake on one Lambda per run | Small, frequent CDC batches on small target tables |
| **Lambda, then Glue when heavy** | `lambda_glue_split` (D97) | Staging on a Lambda that a new file starts; the datalake on the same Lambda for a small batch, on a Glue job for a heavy one | CDC files arriving through the day, mostly small, sometimes big |
| **Lambda, then EMR Serverless when heavy** | `lambda_emr_split` (new) | As above, with the heavy datalake step on the domain's EMR Serverless application | As above, where the domain runs its Spark on EMR Serverless |
| **Glue** | `glue_spark` | Everything on one Glue job | Big or steady volumes, large target tables, today's fin jobs |
| **EMR Serverless** | `emr_serverless_spark` | Everything as one EMR Serverless job run | Very large or long runs, or a domain that already runs Spark on EMR Serverless |

The two split adapters share one job config section (`split`, D97), whose `datalake.adapter` is `glue_spark` or `emr_serverless_spark`; LUMEN's code is the same for both. They are two adapter ids, not one with an option, so the capability manifest (D90) can say which releases run each and routing rules can name either.

**Glue or EMR Serverless.** Both run LUMEN's one Spark entry point and the same load patterns, so the tables come out the same (the conformance suite checks it, D79). The difference is operational:

| | Glue | EMR Serverless |
| --- | --- | --- |
| What is deployed per job | An `AWS::Glue::Job` per object or run group (D86) | Nothing per job: an `AWS::EMRServerless::Application` per domain unit (D81), owned with the other units, and a job run per execution |
| Start-up | Per run | Faster with pre-initialised workers on the application, which bill while they are up |
| Billing | Per DPU-second, 1-minute minimum (D79) | Per vCPU-hour and GB-hour per worker, rounded up to the second with a 1-minute minimum; a Flex rate for executors (EMR pricing page, checked 2026-12-06) |
| Spark version | The Glue version's (Glue 6.1: Spark 4.1.3, the default for new links, D135; Glue 5.1: Spark 3.5.6) | The EMR release label chosen for the application |
| Sizing | Worker type and count, auto scaling | Per-worker vCPU, memory and disk; dynamic allocation |

So Glue is the default for the Spark side. EMR Serverless is for a domain that wants it, for very large runs where its per-vCPU price and sizing pay off, or for a newer Spark than Glue ships.

### Where the setting lives

In the UI the choice sits on the object or the run group: an **Engine** field in the Runtime panel of the object page (D90) and in step 3 of the run group editor (D91). Underneath, it is a runtime setting, not a spec field:

- **Saved with the draft, approved with it** (D82), shown in the spec's review diff, so it is reviewed like the spec.
- **Written to the job config**, not the spec YAML. The spec stays engine-free, so the same spec runs on the local engines and in the PR check, and changing only the engine publishes a new job config without a new spec version (D90).
- **Recorded on every run** with the reason, as D81 already planned: `cdc, pinned: lambda_emr_split (owner) -> heavy batch 1.4 GB -> emr_serverless_spark`.

In the object's runtime settings:

```yaml
runtime:                      # saved with the draft, written to the job config
  engine: lambda_then_spark   # auto | lambda | lambda_then_spark | glue | emr_serverless
  spark_engine: glue          # glue | emr_serverless: the Spark side of lambda_then_spark, and where lambda hands off
  lambda_too_big: hand_off    # engine lambda only: hand_off | fail
  reason: "Files arrive hourly, month-end files are large"
```

Precedence, highest first: the **run group's** engine while the object runs as a member (section 2), the **object's** engine, then `runtime.routing` in config, then `runtime.default`. An operator's pin to a unit (D81) still picks the deployment unit within the chosen engine.

### What PRISM checks

At save and at Publish, against the pinned LUMEN release's manifest (D90) and the object's size class (D81):

| Check | Result |
| --- | --- |
| The release has no runner for the choice, or the runner does not support the source type (`cdc/qlik`, `cdc/aws_dms`) | Refused at Publish, naming the release that has it ("needs LUMEN 0.3.0") |
| `lambda` on an object whose size class is `medium` or `large` | Warning with the figures ("p90 1.2 GB per run, Lambda limit 256 MB") and the cost of the hand-off; refused for `lambda_too_big: fail`, which would fail every big day |
| `glue` or `emr_serverless` on a `small` object that runs often | A hint with the cost: N runs a day at the 1-minute minimum, and the suggestion to use the split or a run group |
| `emr_serverless` without an EMR Serverless application on the domain's repository link | Refused, asking for the `EmrApplicationId` stack parameter (below) |
| A Kafka, Salesforce Pub/Sub or AppFlow source | The CDC choices do not apply; those keep D79's adapters |

### How it fits D97's size routing

D97 made the split the default for `cdc` and put the size decision inside the run: after staging, LUMEN measures what is waiting and keeps the datalake on the Lambda only within `on_lambda_when` (default: the small size class, 256 MB, 2,000,000 rows in, 5,000,000 target rows); a file over `whole_run_on_glue_above_mb` (512) skips the Lambda altogether. D103 keeps all of that and generalises it:

- **The same limits serve every Lambda choice.** `lambda` uses `on_lambda_when` too: a batch over it is handed off whole to `spark_engine` (`lambda_too_big: hand_off`, recorded as `upsized`, D81) or fails (`fail`). A `lambda` job whose hand-off is allowed is published with the Spark job beside it, exactly as the split is; with `fail` it has no Spark job.
- **The split's Spark side is now a choice**, Glue or EMR Serverless. For EMR the Lambda calls `emr-serverless:StartJobRun` on the domain's application with LUMEN's entry point and the job config, instead of `glue:StartJobRun`, and the one-writer lease (D97) works the same.
- **Auto stays D97's routing.** The default rule for `cdc` is the split with Glue, skipped when the job's LUMEN release cannot run it. A domain that runs Spark on EMR changes its routing rule in config, not every object.
- **Size classes do not move by themselves.** A promotion suggestion (D81) on an object pinned to `lambda` says "pinned to Lambda; 6 of the last 14 runs were handed to Glue" and offers the split.
- **DMS full loads.** A DMS task's first `LOAD*` files are usually far bigger than its change files, so they are the typical file that goes to Spark under `whole_run_on_glue_above_mb`, and the change files that follow go back to the Lambda. LUMEN needs the `cdc/aws_dms` reader (D98) on both the Lambda and Spark sides.

### Publishing

- **Templates.** `lambda` adds the Spark job only with `hand_off`. `lambda_emr_split` and `emr_serverless` create no compute of their own: the Lambda (split) or `lumen-launch` (scheduled runs, D95) starts a job run on the domain's application.
- **New shared stack parameters**, added to every template with empty defaults so one parameter file still deploys every stack (D87): `EmrApplicationId` and `EmrJobRoleArn`. The job role needs `emr-serverless:StartJobRun` and `GetJobRun` on that application, and `iam:PassRole` for `EmrJobRoleArn`.
- **Job config.** `prism-job/v1` gains `runtime.engine`, `runtime.spark_engine`, `runtime.lambda_too_big` and, for EMR, `deploy.emr` (`application_parameter`, `entry_point`, `spark_submit_parameters` from the runner options). Other job configs keep their shape.
- **INI section for Control-M** (D95). For an EMR job, `lumen-launch` reads `engine = emr_serverless`, the application id from the stack outputs or an env var, and the entry point, so a Control-M job starts a Glue job, a Lambda or an EMR job run with the same contract.

## 2. Can a run group mix engines?

**No: one engine per run group.** The coordinator's view holds, for these reasons:

- **A group is one job.** It publishes as one `prism-run-group/v1` job config and one CloudFormation job (D91), and runs as one execution in one engine session. The saving a group exists for (one start-up, one minimum charge, D80) only comes from members sharing that session.
- **One unit.** A group runs on one deployment unit, with one IAM role, one concurrency limit and one cost tag (D81). Members on different engines would be different units.
- **Failure and timeouts.** Member isolation, FAIR pools, member timeouts and `group_aborted` (D80) are Spark-session features. A Lambda cannot host a Spark member, and a Lambda has a 30-minute limit (Lambda quotas page, checked 2026-12-06) that a group of members would share.
- **Ordering across engines is orchestration.** Running some members on Lambda and then others on Glue needs something to wait for one and start the other. That is what workflows do (D94), rendered for Control-M, with restart from the failed node. Putting it inside a group would build a second orchestrator inside LUMEN.

What may be mixed inside a group:

- **Source types.** Qlik CDC, DMS CDC, file and JDBC members can share a group, as long as every member's source type is supported by the group's engine in the pinned release. A JDBC member needs the group's job to carry its Glue connection (D99); the group editor shows which members bring one.
- **The split pattern.** A group's engine may be `lambda_then_spark` for CDC and file members: each member keeps **its own staging Lambda** (started by its own file arrival, D97), and the **group's Spark job does every member's datalake step together**, on the group's trigger (`schedule` or `on_inputs`). This is one fixed pattern, not a per-member choice: staging is per object because files arrive per object, and the datalake is where grouping saves money. Members' Lambdas never run the datalake step in this mode.

What the group's engine can be:

| Group engine | Members | Notes |
| --- | --- | --- |
| `glue` (default, today's D91 behaviour) | Any batch source the release supports on Glue | The common case: many small tables, one Glue job |
| `emr_serverless` | Same, on EMR | Runs as one job run on the domain's application |
| `lambda_then_spark` | CDC and file members | Per-member staging Lambdas, grouped datalake on `spark_engine` |
| `lambda` | Small CDC and file members only | Allowed but rarely useful: Lambda already bills per millisecond and starts fast (D80). One invocation loops over the members within the 30-minute limit; the group editor shows the estimate against it |

Rules core checks:

- While an object is a member, the **group's engine wins**. The object's own engine is kept and used again when it runs alone (Run now on the object, or after it leaves the group). The editor shows "Runs on the group's engine (Glue); own setting: Lambda" when they differ.
- A member must be runnable on the group's engine: supported source type in the pinned release, size class allowed for that engine (a `medium` member cannot join a `lambda` group). Large and isolated objects still cannot join (D80).
- **Mixed needs → a workflow.** When a person selects objects whose engines differ and chooses "Add to run group…", the dialog offers either one engine for all (with the cost and size warnings above) or "Create a workflow" with one run group node per engine (D94).

Example of the workflow answer, for a source system with many small CDC tables and two large ones:

```yaml
workflow: fin_cdc_daily
domain: finance_accounting
trigger: {type: on_inputs, wait_limit_minutes: 60}
nodes:
  - {name: small_tables, run_group: fin_cdc_small}        # engine: lambda_then_spark, Spark side Glue
  - {name: ledger, object: fin.ledger_entry}              # engine: emr_serverless, large
  - {name: balances, model: daily_balance, after: [small_tables, ledger]}
```

## 3. The Athena and Spark split as a declared step pattern

### What the existing jobs do

Several existing jobs split the work in two: the heavy SQL (wide joins and aggregates over large, well-partitioned tables) runs in Athena and writes its result to a scratch table with `CREATE TABLE AS SELECT`; then a Spark job reads the scratch table and merges it into the target or overwrites it. Athena is attractive for that first half because it needs no cluster sizing, prunes partitions well and bills by data scanned; Spark is kept for the load, where the MERGE, the audit columns and the table maintenance are.

Written by hand, the pattern has the problems the master-job scan showed (D94): scratch table names and buckets in code, scratch tables never cleaned up, an Athena failure that reruns everything, a Spark job sized for its biggest day waiting while Athena works, and no record of what Athena scanned or cost.

### How it is declared

On a multi-step model (`build.mode: steps`, D94), any step may say where it runs:

```yaml
build:
  mode: steps
  steps:
    - name: events_in_term
      type: sql
      compute: athena                 # spark (default) | athena
      materialize:                    # only for compute: athena
        as: ctas                      # ctas (a scratch table in the catalog) | unload (files only)
        format: parquet
        partition_by: []              # optional; at most 100 partitions per CTAS (Athena limits page, checked 2026-12-06)
      sql: |
        SELECT party_id, COUNT(*) AS events, MAX(event_ts) AS last_event_ts
        FROM events e
        JOIN terms t ON e.party_id = t.party_id AND e.event_date BETWEEN t.term_start AND t.term_end
        WHERE e.event_date >= :interval_start
        GROUP BY party_id
    - name: profile
      type: join
      primary: party
      joins:
        - {with: events_in_term, on: [[party_id, party_id]], type: left}
  output: profile
key: [party_id]
history: scd1
load: {pattern: merge, change_detection: record_hash, publish: wap}
```

Rules core checks before a model can be saved:

- **Athena steps come first.** An Athena step reads only inputs (catalog tables) and earlier Athena steps; Athena cannot see Spark's temporary views. A Spark step may read an Athena step's output, which is the scratch table. So a model is an **Athena phase** followed by a **Spark phase**. Going back to Athena after a Spark step is refused; that is two models in a workflow.
- **The load is always Spark.** The target is written by LUMEN's load patterns (merge, full, append, SCD1, SCD2), with WAP, record hash and audit columns, exactly as for any model (D94). Athena can run `MERGE INTO` on Iceberg tables, but one implementation of the load patterns keeps every target consistent. A model whose steps are all Athena still loads through Spark; for `pattern: full` that is a short overwrite from the scratch table.
- **Dialect.** Athena steps are written in Athena SQL (Trino) and parsed with sqlglot's Athena dialect at save (sqlglot is approved, D94). Typed steps (`join`, `aggregate`, `latest_per_key`, ...) may also be `compute: athena`; LUMEN compiles them to Trino SQL, as it compiles them to Spark SQL.
- **Parameters** are bound by Athena (`EXECUTE ... USING` on a prepared statement), never pasted in, as for Spark.
- **Inputs read at fixed snapshots.** LUMEN pins each Iceberg input's snapshot at the start of the run and the Athena step reads it with `FOR VERSION AS OF`, so the Athena phase and the Spark phase see the same data, and a restart reads the same data again.
- **Size.** The query text is at most 262,144 bytes and cannot be raised (Athena quotas page, checked 2026-12-06); core checks the compiled text.

**Locally** every step runs in DuckDB, as models do today (D51): sqlglot transpiles the Athena SQL to DuckDB, and the preview labels Athena steps. Local results are the check that the SQL is right, not a measure of Athena's speed or cost.

**Import existing job** (D94): the agent recognises an Athena client call that runs a CTAS, followed by a Spark read of that table, and proposes `compute: athena` steps for it.

### How it runs

```text
Control-M job  ->  lumen-launch run <section>
  1. Athena phase (on the scheduler host, no Spark workers yet)
       for each Athena step, in order:
         reuse the scratch table if a previous attempt of the same run finished it (same spec digest, same input snapshots)
         else StartQueryExecution (CTAS or UNLOAD) in the domain's workgroup, poll, record bytes scanned and time
  2. Spark phase
       start the Glue job or EMR job run with the scratch table names as arguments
       Spark steps read the scratch tables, the load writes the WAP branch, audit, publish (D94)
  3. Clean up the run's scratch tables after the publish
```

Why the Athena phase runs from `lumen-launch`: it only starts queries and polls, so running it on the scheduler host costs nothing, while running it inside the Glue job would bill every worker for the whole time Athena works. When no launcher is involved (an object's Lambda, or a run started by the split), LUMEN's Spark entry point runs the Athena phase itself before it starts the Spark work, with a warning in the run record about the idle time.

In the job config, `prism-model/v1` gains `phases`:

```json
"phases": [
  {"name": "athena", "steps": ["events_in_term"], "workgroup_parameter": "AthenaWorkGroup",
   "scratch": {"database_parameter": "ScratchDatabase", "uri_parameter": "ScratchUri", "retention_days": 7}},
  {"name": "spark", "adapter": "glue_spark", "steps": ["profile"]}
]
```

and `requires` lists `step_compute:athena`, so the Publish gate (D90) refuses a model whose pinned LUMEN release cannot run it.

### Scratch tables

| Concern | Plan |
| --- | --- |
| **Where** | A scratch database and S3 prefix per domain and environment, from new shared stack parameters `ScratchDatabase` and `ScratchUri` (with `AthenaWorkGroup`). Never in the spec. Shared infrastructure owns the database, the bucket and its lifecycle rule. |
| **Name** | `<model>__<step>__<run key>`, where the run key is a short hash of the model, business date and run id. Files under `<ScratchUri>/<model>/<run id>/<step>/`. Tagged (table properties) with run id, spec digest and input snapshot ids. |
| **Format** | Parquet, not Iceberg: a scratch table is written once and read once, so Iceberg's metadata buys nothing. Unpartitioned by default. |
| **CTAS or UNLOAD** | CTAS registers a table, so Spark reads it by name and the preview can show it. UNLOAD writes only files and leaves no catalog entry, which suits very large results and domains that do not want scratch tables in the catalog; Spark reads the path. |
| **Restart** | A failed Spark phase reruns without rerunning Athena: LUMEN finds the scratch tables of the same run whose tags still match and reuses them. A changed spec or a moved input snapshot means the Athena step runs again. |
| **Cleanup after success** | After the publish, LUMEN drops each scratch table and deletes its prefix. Dropping a Parquet table in the catalog does not delete its files, so LUMEN deletes them itself. |
| **Cleanup after failure** | Scratch tables of a failed run are kept for `retention_days` (config, default 7), for restart and for a person to inspect ("Open scratch table" on the run). |
| **Backstops** | A LUMEN maintenance command (`lumen scratch sweep`, scheduled per domain) drops catalog entries and prefixes older than the retention whose run is finished; the scratch prefix has an S3 lifecycle expiry a little longer than the retention, so files are never kept forever even if the sweep never runs. |
| **Access** | Scratch tables hold intermediate results of classified data, so the scratch database gets the strictest classification of the model's inputs (by lineage, D101), and only the domain's job role reads it. |

### Cost

- **What Athena charges.** $5 per TB scanned, rounded up to the megabyte with a 10 MB minimum per query; or capacity reservations at $0.30 per DPU-hour, at least 4 DPUs and 1 minute (Athena pricing page, checked 2026-12-06). Data scanned is what matters, so Athena steps should filter on partition columns and read columnar inputs (Iceberg and Parquet are).
- **Measured per step.** LUMEN records bytes scanned and execution time for every Athena step (from the query's statistics) in the run record and its `iris-evidence/v1` events, so the model page shows scan and cost per step and per run, and the size class (D81) can take Athena into account.
- **Guardrails.** One workgroup per domain and environment, with a per-query scan cutoff set by shared infrastructure, cost allocation by the workgroup's tags, and its own results location. A step may declare `max_scan_gb`: a run over it is marked `warn`, and over twice it `fail` (from config), so a query that lost its partition filter is caught on the first day, not on the bill.
- **Choosing.** The model page compares the last runs' Athena cost with what the Spark phase would have cost for the same steps where both have been run, so a person can move a step between `athena` and `spark` with numbers rather than habit.

### Failure handling

| Failure | What LUMEN does |
| --- | --- |
| Query fails on syntax or semantics | Fail the step, no retry; the message and query id are on the run. Should not happen in prod, because the PR check compiles the SQL against the release's Athena dialect |
| `TooManyRequestsException` (active DML queries are a per-account quota shared by every workgroup: 150 in us-east-2, Athena quotas page, checked 2026-12-06) or `ThrottlingException` | Retry with backoff, up to a limit from config; the wait is recorded so a domain that keeps hitting the quota sees it |
| Timeout (DML queries stop at 30 minutes by default; raisable to 240) | Fail the step with a hint: filter more, add `materialize.partition_by`, split the step, or move it to Spark |
| Athena internal error or "resources exhausted" | Retry once; then fail with the same hint |
| Spark phase fails | Usual model failure (D94); the scratch tables stay for the restart |
| The Control-M job is killed | `lumen-launch` stops the running query (`StopQueryExecution`) as it stops a Glue run (D95), and leaves the scratch tables for the retention |
| Leftover table of the same name from a crashed attempt | Reused if its tags match and it was completed, else dropped and recreated |

## 4. The MDM JSON feed

> Built differently in D178, see `docs/json-files.md`: the file is split and unchanged records are dropped before Spark
> or Athena, and JSON columns and `child_tables` replace the `flatten` block. This section is kept as the first design.

### What the feed looks like

An external customer identity (MDM) tool exports its golden records as JSON. In generic terms, typical of such tools:

- One record per **entity** (a person or an organisation), with an id, an entity type, created and updated times.
- **Attributes as named arrays**: each attribute (name, birth date, address, phone, identifier) is a list of values, because the tool keeps every source's value; each value carries a flag for the surviving ("winner") value, its source, and its own id.
- **Nested attributes**: an address value is itself a set of attributes (lines, city, postcode, country), each again a list of values.
- **Crosswalks**: the source systems and source keys that contributed to the entity.
- Sometimes **relations** between entities as separate records.
- Hundreds or thousands of attribute names, new ones appearing without notice, and single records that can be very large.

Today the team flattens it with Athena (JSON functions and `UNNEST` over a raw table) plus Spark for the load. The plan keeps that combination available, and makes the parsing declared, measured and incremental.

### Why it is heavy, and what fixes each part

| Cause | Fix |
| --- | --- |
| One big JSON array per file, or multi-line JSON: Spark cannot split it, so one task parses the whole file | Ask the producer for JSON Lines in many files; otherwise LUMEN converts the file to JSON Lines with a streaming parser as the first step (`layout: json_array`), on Lambda for small files and on the Spark driver's side for big ones |
| Schema inference over the whole feed: reads everything twice and builds a struct with thousands of fields that changes when an attribute appears | Never infer. The raw layer keeps the JSON text; the flatten uses a schema of only the declared paths |
| Parsing the same JSON once per extracted column (`get_json_object` per column) | One parse per record into a struct pruned to the declared paths, then select from it |
| Full exports that resend every entity every day | Hash each entity's normalised JSON (keys sorted) in the raw layer; entities whose hash has not changed are dropped before any flattening |
| Child arrays exploded for every entity, every run | Children are flattened only for changed entities, and replaced per parent (below) |
| A few entities with thousands of values (skew) | Adaptive query execution's skew handling, and a salted explode for paths the profile marks as skewed |
| One giant table of everything | An entity table, child tables for nested arrays, and an optional long table for undeclared attributes |

### The two layers

1. **Raw (staging).** One row per entity per file: the landing columns (`batch_id`, `load_timestamp`, `record_hash`, `op_type`, `schema_version`, `source_file`), the entity key, entity type, updated time, and the JSON text. It is a plain append, cheap at any size, splittable, and never fails on a new attribute. `record_hash` is the hash of the normalised JSON.
2. **Flattened (datalake).** The declared tables, loaded with the datalake's SCD2 (`record_effective_date`, `record_expiration_date`, `latest_row_indicator`, D58), from the changed entities of the batch only.

### How it is declared

A new source type, `file_json` (an open item since the starter plan: "other file formats"), with its options validated by the pinned release's schema (D90), and a `flatten` section:

```yaml
source:
  connector: file_json
  location: landing/customer/mdm/customer_entity/
  file_pattern: "entities_*.json.gz"
  options:
    layout: json_lines              # json_lines | json_array | concatenated
    record_path: "$"                # for json_array: where the records are, e.g. "$.entities[*]"
    key: {path: "$.id", column: entity_id}
    entity_type: {path: "$.type", keep: [person]}
    updated_at: {path: "$.updated_time", type: epoch_millis}
    deleted_when: {path: "$.status", equals: deleted}
flatten:
  compute: spark                    # spark | athena (runs as an Athena phase, section 3)
  value_rule:                       # how multi-valued attributes are read
    values_path: "$"                # an attribute is an array of value objects
    winner_flag: "is_winner"        # the field that marks the surviving value
    value_field: "value"
  entity:
    table: customer
    columns:
      - {name: first_name, path: "$.attributes.first_name", pick: winner}
      - {name: last_name,  path: "$.attributes.last_name",  pick: winner}
      - {name: birth_date, path: "$.attributes.birth_date", pick: winner, type: date, classification: personal}
      - {name: segment,    path: "$.attributes.segment",    pick: winner}
  children:
    - table: customer_address
      path: "$.attributes.address"  # one row per address value
      key: [entity_id, address_id]
      columns:
        - {name: address_id, path: "$.id"}
        - {name: is_winner,  path: "$.is_winner", type: boolean}
        - {name: line_1,     path: "$.value.line_1",   pick: winner}
        - {name: city,       path: "$.value.city",     pick: winner}
        - {name: postcode,   path: "$.value.postcode", pick: winner, classification: personal}
    - table: customer_crosswalk
      path: "$.crosswalks"
      key: [entity_id, source_system, source_key]
      columns:
        - {name: source_system, path: "$.source"}
        - {name: source_key,    path: "$.value"}
  undeclared: long_table            # long_table | report_only
  on_new_attribute: record          # record | fail
```

- **`pick`** says what to do with a list of values: `winner` (the flagged value; the first by position if none is flagged), `first`, `all` (an array column), or `count`.
- **Child tables** are keyed by the parent key plus their own key, and synchronised **per parent**: when an entity changes, its child rows that are not in the new version are closed (SCD2) or deleted (SCD1). Without that rule, an address removed in the MDM tool would stay current for ever.
- **The long table** (`customer_attribute`: entity_id, attribute path, value, is_winner, source, batch) keeps every attribute nobody declared, one row per value, so nothing is lost and a new attribute can be queried the day it appears. It is optional because it can be the largest table of the domain.
- **Deletes.** `deleted_when` (or an entity missing from a full export, with `full_export: true`) closes the entity and its children.
- **One spec, several tables.** The feed is one source object, one landing location and one batch, so the entity, child and long tables are loaded together by one run and share the batch id; a person reviews and publishes them as one change. This is new: until now one spec meant one datalake table. Every table still has its own columns, tests, classification and lineage, listed under the object in the navigation (domain › source system › object › tables).

### How it scales

- **Routing.** A full export is `large` by size class (D81) and goes to Glue or EMR Serverless; small delta files (if the tool also sends changes during the day) can be `small` and run on the split pattern (section 1), with the raw layer on Lambda.
- **Spark path.** Read the raw rows of the batch, drop unchanged hashes (an anti-join on key and hash against the raw layer's latest row), parse each JSON once with `from_json` into the pruned schema, select the entity columns, `inline` each child array, and load every table. One pass over the changed entities.
- **Athena path** (`compute: athena`). The same declaration compiles to Trino SQL over the raw table: `json_extract` and `json_extract_scalar` for scalars, `CAST(json_extract(...) AS ARRAY(JSON))` with `CROSS JOIN UNNEST` for arrays, `filter` and `element_at` for the winner value. One CTAS per output table into the scratch database, then Spark loads each into the datalake. This is today's team pattern, declared, with the scratch, cost and failure rules of section 3.
- **Same answer both ways.** LUMEN's golden tests run both compilations on the same fixtures and compare the tables, so a feed can move between Spark and Athena with confidence.
- **Layout.** The raw layer is partitioned by load date; the flattened tables are bucketed by entity key, so per-parent synchronisation reads only the buckets it changes.

### Onboarding and drift in PRISM

- **Profile a sample** (the wizard's profile step, D53): PRISM walks the sample JSON and lists every attribute path with how often it appears, its type, the longest list it holds, an example value (masked for classified-looking paths), and whether a winner flag is present. Locally this uses DuckDB's JSON reader on the sample.
- **Pick what to bring**: the person ticks paths as entity columns or as child tables, in a form, never in YAML. The AI draft (D29) proposes a first selection and column names from the profile and the linked Jira story (D85).
- **Run locally**: the local engine flattens the sample with DuckDB and loads every table, so the tests and the preview work before AWS.
- **Drift**: every run records the attribute paths it saw that are not declared (path, count, first seen). The object page shows "12 new attributes since v3" with "Review new attributes", which opens the spec editor with them listed, like the new-column review for CSV files. The load does not fail unless `on_new_attribute: fail`.
- **Personal data**: almost everything in such a feed is personal data. Columns carry a classification, the raw and long tables get the strictest one, and a classified column needs the steward's sign-off (D82).

## What LUMEN needs

To add to the LUMEN handoff brief (project files, outside this repository):

| Need | For | Detail |
| --- | --- | --- |
| `runtime.engine` in `prism-job/v1` | 1 | Honour `engine`, `spark_engine` and `lambda_too_big`; record the engine and reason on every run |
| `lambda_pyiceberg` hand-off | 1 | Use `on_lambda_when` for whole Lambda runs; hand off to the Spark job (`upsized`) or fail |
| `lambda_emr_split` | 1 | D97's split with `emr-serverless:StartJobRun` for the datalake step, the same lease |
| `emr_serverless_spark` batch adapter | 1, 2 | Same Spark entry point as Glue, arguments from the job config, application id from `EmrApplicationId` |
| `cdc/aws_dms` reader on Lambda and Spark | 1 | D98's three fields on both sides |
| Run groups on EMR and on the split | 2 | `prism-run-group/v1` with `engine: emr_serverless`; with `lambda_then_spark`, per-member staging Lambdas and one grouped datalake job |
| `lumen-launch` engines | 1, 3 | Start EMR job runs; run a model's Athena phase, stop queries on a kill |
| Athena phase | 3 | Run `compute: athena` steps (CTAS or UNLOAD) in the domain's workgroup with bound parameters and pinned snapshots; reuse matching scratch tables on restart; retries and failure classes above; bytes scanned and time per step in the run record |
| Step compiler for Trino | 3, 4 | Typed steps and the JSON flatten compiled to Athena SQL, with golden tests against the Spark compilation |
| Scratch lifecycle | 3 | Drop tables and delete prefixes after publish, keep failed runs' tables for the retention, `lumen scratch sweep` |
| `file_json` reader | 4 | JSON Lines, array and concatenated layouts (streaming conversion), key, type filter, updated time, deletes; raw layer with the normalised-JSON hash |
| Flatten on Spark | 4 | Pruned schema from the declared paths, one parse per record, `pick` rules, child arrays, long table, skew handling |
| Multi-table object load | 4 | Several datalake tables per spec in one run and one batch, children synchronised per parent |
| Drift report | 4 | Undeclared attribute paths per run in the run record, for PRISM's review |
| Capability entries | all | `runner:lambda_emr_split`, `runner:emr_serverless_spark`, `step_compute:athena`, `source_type:file_json`, `flatten:athena`, `flatten:spark` in `lumen-release/v1` (D90) |

## Steps

1. **Engine setting in PRISM**: `runtime.engine`, `spark_engine` and `lambda_too_big` in the object's runtime settings and the run group editor, the checks above, the run reason, routing precedence; `lambda_emr_split` and `emr_serverless_spark` templates with `EmrApplicationId` and `EmrJobRoleArn`; INI fields for `lumen-launch`. Builds on D97.
2. **Run group engines**: the group's engine (`glue`, `emr_serverless`, `lambda_then_spark`, `lambda`), member checks, "Create a workflow" from a mixed selection (needs workflows, D94 step 4).
3. **Athena steps**: `compute: athena` and `materialize` on model steps, the Athena-first rule, sqlglot Athena dialect check, local DuckDB run, `phases` in `prism-model/v1`, `ScratchDatabase`, `ScratchUri` and `AthenaWorkGroup` parameters, cost and scan per step on the model page. Needs D94's multi-step models first.
4. **JSON feeds**: `file_json` with profiling and the path picker, the raw layer, `flatten` with entity, child and long tables, multi-table objects in the navigation and the editor, local flatten on DuckDB, drift review.
5. **LUMEN releases** for each of the above, in the same order; PRISM's Publish gate keeps each feature behind the release that has it (D90).

## Open questions

- Whether the organisation already runs Spark on EMR Serverless anywhere, and if so who owns the applications (per domain unit, D81, or shared).
- Athena workgroups: one per domain and environment (proposed), the per-query scan cutoff, and whether capacity reservations are used for the heavy jobs.
- Whether existing Athena steps write scratch tables as Parquet or Iceberg, and whether anything downstream reads them (then they are not scratch).
- The MDM feed's real layout: JSON Lines or arrays, file sizes, full exports or deltas, how deletes and merges of entities (two entities becoming one) are sent, and whether relations come in the same files.
- Whether a merge of two MDM entities should close the losing entity with a pointer to the winner (a `merged_into` column), which consumers of a customer master usually need.
- Which undeclared attributes justify the long table's cost, or whether `report_only` is enough.
- Whether the split's grouped datalake (section 2) should wait for every member's staging (`on_inputs`) or run on a schedule.
