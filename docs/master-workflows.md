# Complex master workflows (D94, D95)

Design only. How PRISM should author master jobs that today are one long hand-written Spark script with many steps, and the workflows that chain several such jobs together. It builds on the Models page (D50 to D52), run groups (D80, D91), the runtime split (D79 to D81), the AWS integration (D83), domain publish (D86, D87, D92) and the LUMEN capability catalogue (D90).

The rule stays the same as everywhere else: **PRISM authors, tests and publishes; LUMEN runs; Control-M schedules**, through the launcher the organisation already uses (below). Nothing in this design makes PRISM run anything in AWS or in Control-M. Master is in scope (the person, 2026-12-05), and mart will follow on the same model spec and the same workflows.

## The short answer

There are two levels, and PRISM needs both:

1. **A multi-step model** (inside one job). A master table is usually built from many inputs through a chain of intermediate results: latest row per key, a pivot, a few aggregates, a big join, a final projection, then a load. PRISM expresses that as a model spec with `build.mode: steps`: a small graph of **named steps**, each a typed step (latest per key, join, derive, pivot, aggregate) or a plain SQL `SELECT`, over the inputs and earlier steps. The load is declared, not coded: key, history, change detection, what to do with no rows. LUMEN runs all steps of one model in **one engine session** as temporary views, the way the hand-written job does, so nothing extra is written between steps unless a step asks for a checkpoint. A big model can be cut into stages: a step that keeps its rows (`keep`: cache, persist, checkpoint or a work table) ends a stage, and steps can carry Spark hints (broadcast, repartition, coalesce), as a hand-written job does with DataFrames (D156).
2. **A workflow** (across jobs). A workflow spec chains object loads, run groups, models, waits for inputs, control gates, branches, notifications and existing jobs not built in PRISM, with dependencies between them. PRISM publishes it as one job config, `prism-workflow/v1`, and renders it for **Control-M**, the scheduler already in use: a Jobs-as-Code folder whose jobs call the existing launcher with a parameter file per node, which PRISM also generates. Other orchestrators are renderers of the same neutral plan, added only if a domain needs one.
3. **Write, audit, publish (WAP).** Every model writes to an Iceberg branch, its tests and controls run on that branch, and only a passing run is published to `main` by a fast-forward. Consumers never see a failed load, and a workflow can publish all its tables together at the end.

Downstream jobs find changed rows in the change list of their input table (D187), with each consumer's position kept in the central control tables, never by "processed" flags written back into the tables. Parameters, branching and restart are designed into both levels, with a small expression language instead of Python, so every condition can be checked in PRISM, shown in the UI and rendered for any orchestrator.

## What the scanned job shows

A real master job (a long, multi-step Glue PySpark script) served as the reference. Its names, tables and systems stay out of this repository; the pattern is what matters. In generic terms:

- **Purpose**: one row per account (a household-like grouping of parties), with the primary party's details, tenure, counts of service activity in the current term, bookings in the current term, and the products held by product line.
- **Inputs**: about a dozen tables, almost all of them other domains' master tables, one read from a second catalog in another account.
- **Steps**, all as Spark SQL into temporary views in one session:
  1. A large `SELECT DISTINCT` over the primary party table (latest row per key by `ROW_NUMBER()`), with about ten `LEFT JOIN`s to sub-queries. The sub-queries filter by status, parse a composite reference into its key parts with `regexp_extract`, `SUBSTR` and zero padding, and join on casted keys (`CAST(... AS INT)`, `AS DECIMAL`) and on **date ranges** (`event_date BETWEEN term_start AND term_end`). `CASE` expressions by product line turn product rows into status and policy-number columns per line.
  2. A separate aggregate: counted service events per party in the current term.
  3. An aggregate per account: `SUM(CASE WHEN role = primary ...)`, `MAX(CASE ...)` for the primary party's values, and `CONCAT_WS(',', COLLECT_SET(...))` lists of all parties' active products.
  4. A join of the latest history row per primary party (`ROW_NUMBER()` by update time, plus a "latest" flag) with that aggregate.
  5. A final projection of about 60 columns, with one cleanup expression.
  6. Change detection: an MD5 hash over all columns, then an anti-join against the hashes already in the target, so only new or changed rows go on.
  7. Audit columns: processed flags set to `N`, insert and update timestamps in a local time zone, the run id as inserted and updated by, and load timestamps in UTC; then `dropDuplicates()`.
  8. **Load only when there are rows**: if the target exists, an Iceberg `MERGE` on the trimmed business key that updates every column except the key and the insert columns, and inserts the rest; otherwise `CREATE TABLE ... AS SELECT` with table properties (target file size, snapshot age) and a partition column.
  9. The header also says the job sets a "daily processed" flag on the master table for downstream jobs and writes a log row to an audit table. Those steps are not in the scanned pages, so this design only assumes they exist.
- **Configuration in the code**: the account id, the warehouse bucket, catalog names and the region are literals, and a block of commented lines swaps in pre-production table names.
- **Errors**: every function re-raises; a failure anywhere reruns the whole job from the start.

Things PRISM should catch in a job like this, which a reviewer of one long script easily misses:

| In the script | Risk | What PRISM does |
| --- | --- | --- |
| A join whose key conditions are commented out, leaving only one id | Fan-out: one account matches many products, and `DISTINCT` or `dropDuplicates()` hides it | Step preview reports matched, unmatched and fan-out rows per join (as D51 does today) and the `key_unique` test fails the run before the load |
| Joins on `CAST(a AS INT) = CAST(b AS INT)` and string keys padded by hand | Silent mismatches, slow joins | Preview flags joins between different types; the agent suggests conforming the key once in a base model |
| Account id, bucket, catalog names, pre-prod swaps in code | Wrong environment, secrets near code | Inputs name catalog objects; physical names come from the job config and stack parameters per environment (D86) |
| Audit times in a local time zone | Breaks the UTC standard (CLAUDE.md) | Standard audit columns in UTC; a local business date is a built-in parameter when the business needs it |
| Hash over every column built by hand | Columns added later change every hash; types render differently | LUMEN's record hash (LUMEN brief 7.3) over the business columns, the same everywhere |
| No tests or controls | Bad data reaches consumers | Generated tests, business rules and SQL controls (D50, D63) run before the load commits |
| Whole job reruns on failure | Long reruns, no partial progress | Restart from the failed node; optional checkpoints inside a model |
| Tests, if any, after the write to the live table | Consumers read bad data before anyone notices | Write, audit, publish: the run writes to a branch and only a passing audit reaches `main` |
| Processed flags updated on the master for downstream jobs | Row-level updates on every run, full scans for unprocessed rows, snapshot build-up, storage request and audit-log cost | Reads of a change list (D187), positions in the control tables (below) |
| Personal data in the output (names, contact details, dates of birth) | Exposure without review | Output columns inherit classification from their inputs by lineage; a classified column needs the steward's sign-off (D82) |

## Level 1: the multi-step model

### Step types

Each step has a `name` (its view name), a `type`, and a body. It reads inputs (by alias) and earlier steps (by name); the graph must be acyclic and every step must be used by the output. The step types cover everything the scan does, and each has a form in the UI and compiles to one `SELECT`:

| Type | What it does | Where the scan uses it |
| --- | --- | --- |
| `latest_per_key` | Keep one row per `partition_by`, first by `order_by`, with an optional filter | Latest party row by term end; latest history row by update time |
| `derive` | Add or replace columns with SQL expressions, and filter rows | Parse a composite reference into key parts; zero-pad codes; status filters |
| `join` | A primary and joined inputs or steps, with key pairs (expressions allowed), join type, and an optional `within` range (`column` between `from` and `to`) | The ten left joins; the term-window joins |
| `pivot` | Turn rows into columns: one set of measures per listed value of a column | Status and policy number per product line |
| `aggregate` | Group by columns, with measures; a measure can have its own `where` (conditional aggregate) and `list_distinct` | Counted events per party; primary-only `SUM`/`MAX`; lists of active products |
| `union` | Stack steps with the same columns | (not in the scan; common in masters) |
| `sql` | Any single `SELECT` over inputs and earlier steps | Any step a form cannot express |

The output step is named in `build.output`. Its columns become the model's columns, as today.

A step can also run in Athena (`compute: athena`, D103): Athena steps come first and write run-named scratch tables that the Spark steps and the load read (`docs/engine-choice-and-athena-steps.md`).

A typed step is better than SQL wherever it fits: the form checks the columns as you type, the agent edits it safely, the preview can say which join fans out, and column lineage is exact. A `sql` step is always allowed, so nothing is ever blocked by a missing form. Step types come from the LUMEN release the domain pins (`step_types` in `lumen-release/v1`, D90), so a release that adds one makes it appear in the palette with no PRISM change; the seven above are the first release's set.

### Inputs and how they are read

Inputs stay as in D50 (catalog objects or other models, each with an alias), with three additions:

- `read`: `current` (latest row per key; `is_current` on an SCD2 datalake table; the default, as D51 does locally), `history` (every version, for point-in-time joins), or `changes` (only the keys changed since this model last ran, from the input's change list, as in "Reading it" in `docs/change-list.md`). Locally `changes` still reads every current row.
- `filter`: an optional SQL condition applied at read time.
- `catalog`: optional, a logical catalog name for an input that lives in another catalog or account (the scan reads one table that way). The domain's configuration maps the name to a real catalog per environment; the spec never holds an account id.

### Parameters

- **Built in**, provided by LUMEN on every run: `business_date`, `run_id`, `interval_start`, `interval_end`, `business_date_local` (the business date in the domain's time zone from config), and calendar facts from the domain's business calendar (`is_month_end`, `is_business_day`).
- **Declared** in the spec under `params`, each with a name, type (`string`, `integer`, `decimal`, `date`, `boolean`), default and description; a workflow or a run can override them.
- In SQL they are written `:name` and **bound by the engine** (DuckDB and Spark SQL both bind named parameters), never pasted into the SQL text.
- Environment values (catalogs, locations, accounts, regions) are **not** parameters: they come from the job config's `settings` and the stack parameters, as for every published job (D86).

### The load, declared

```yaml
key: [account_id]
history: scd1            # scd1 | scd2
load:
  pattern: merge         # merge | full | append
  change_detection: record_hash
  when_no_rows: skip     # skip | succeed_empty | fail
  delete_missing: false  # true: keys no longer produced are closed (scd2) or deleted (scd1)
  publish: wap           # wap (default): write to a branch, audit, then fast-forward main | direct
table:
  partition_by: [region_code]
  options: {}            # table properties beyond the layer's standard, checked against the LUMEN release's schema
```

That replaces, in the scan: the table-exists check, the create-table-as-select with its properties, the hash and anti-join, the `MERGE` that leaves the key and insert columns alone (`created_ts` is kept, `updated_ts` set, D51), the audit columns, and the "only when rows were produced" branch. Table properties such as target file size and snapshot age are a per-layer standard in config, and snapshot expiry is LUMEN's maintenance job, not each model's.

Two steps of the scan are deliberately **not** carried over:

- **Processed flags for downstream jobs.** The scan sets an indicator to `N` on every row it writes, and a downstream job later sets it to `Y` on the rows it took, so the next run can find rows not yet processed. On Iceberg that design is expensive and fragile:
  - every run ends with a row-level `UPDATE` of the rows it read, which writes delete files (merge-on-read) or rewrites whole data files (copy-on-write), so the table is rewritten as often as it is read;
  - finding unprocessed rows means scanning the table for the flag, because a flag is not a partition and file statistics do not help much;
  - every update is a new snapshot, so snapshots and small delete files pile up, reads slow down, and compaction and snapshot expiry have more to do;
  - all of that is storage requests (object store API cost) and, where data events are audited, a matching audit-log volume and cost;
  - one flag serves one consumer: a second consumer needs a second flag, and the producer's table changes every time a consumer is added.

  PRISM does not write processed flags. A consumer reads **only what changed since it last ran**, from the input's change list (`read: changes`, `docs/change-list.md`). The list is a table of its own that loads only add to, because Iceberg's incremental read returns nothing for a table written with MERGE (D187). Each consumer's position, per input, is kept in the **central control tables** in DynamoDB that the solution architect is designing (D83), not in the producer's table, so any number of consumers read the same table without touching it, and a rerun or backfill moves a consumer's position back without updating a single row. An existing consumer that still reads a flag is moved to `read: changes` when its job is brought into PRISM; until then it keeps its current job, outside PRISM. The **Import existing job** agent recognises flag reads and writes and proposes this replacement.
- **The audit table.** Every run already writes a run record with per-step row counts and timings, control results and `iris-evidence/v1` events, and LUMEN reports runs to the same control tables. A domain that needs the old audit table reads it from those.

### An example, in generic terms

A master of accounts, close to the scanned job's shape, in a made-up domain:

```yaml
spec_version: 1
domain: customer
model: account_profile
layer: master
description: One row per account with the primary party's details, activity counts in the current term, and contracts held by product line.
owner: domain owner
inputs:
  - {ref: account_party, alias: party, kind: model}                 # parties per account, with role and term dates
  - {ref: party_history, alias: hist, kind: model}
  - {ref: service_case, alias: cases, kind: object, filter: "status = 'CLOSED'"}
  - {ref: booking, alias: bookings, kind: object}
  - {ref: contract, alias: contracts, kind: model, catalog: partner}  # lives in another catalog
params:
  - {name: primary_role, type: string, default: "PRIMARY", description: Role code of the primary party}
build:
  mode: steps
  output: profile
  steps:
    - name: party_term
      type: latest_per_key
      from: party
      partition_by: [account_id, party_id, role]
      order_by: ["term_end_date DESC"]

    - name: cases_keyed
      type: derive
      from: cases
      columns:
        - {name: account_id, expr: "regexp_extract(case_ref, '^([^-]+)', 1)"}
        - {name: party_id, expr: "regexp_extract(case_ref, '-(.*)-', 1)"}

    - name: contracts_by_line
      type: pivot
      from: contracts
      group_by: [party_id]
      pivot_column: product_line
      values: {LINE_A: line_a, LINE_B: line_b}
      measures:
        - {name: status, expr: "MAX(contract_status)"}
        - {name: contract_id, expr: "MAX(contract_id)"}

    - name: party_activity
      type: join
      primary: party_term
      joins:
        - input: cases_keyed
          how: left
          on: [{left: party_term.account_id, right: account_id}, {left: party_term.party_id, right: party_id}]
          within: {column: cases_keyed.closed_date, from: party_term.term_start_date, to: party_term.term_end_date}
        - input: contracts_by_line
          how: left
          on: [{left: party_term.party_id, right: party_id}]
      columns:
        - {name: account_id, expr: party_term.account_id}
        - {name: party_id, expr: party_term.party_id}
        - {name: role, expr: party_term.role}
        - {name: case_id, expr: cases_keyed.case_id}
        - {name: line_a_status, expr: contracts_by_line.line_a_status}
        - {name: line_a_contract_id, expr: contracts_by_line.line_a_contract_id}

    - name: account_rollup
      type: aggregate
      from: party_activity
      group_by: [account_id]
      measures:
        - {name: primary_cases_term, expr: "COUNT(DISTINCT case_id)", where: "role = :primary_role"}
        - {name: all_parties_cases_term, expr: "COUNT(DISTINCT case_id)"}
        - {name: primary_line_a_status, expr: "MAX(line_a_status)", where: "role = :primary_role"}
        - {name: active_line_a_contracts, list_distinct: line_a_contract_id, where: "line_a_status = 'ACTIVE'"}

    - name: profile
      type: sql
      sql: |
        SELECT h.account_id, h.party_id AS primary_party_id, h.region_code, h.join_year,
               r.primary_cases_term, r.all_parties_cases_term,
               r.primary_line_a_status, r.active_line_a_contracts
        FROM (SELECT * FROM hist WHERE role = :primary_role) h
        LEFT JOIN account_rollup r ON r.account_id = h.account_id
key: [account_id]
history: scd1
load: {pattern: merge, change_detection: record_hash, when_no_rows: skip}
table: {partition_by: [region_code]}
tests:
  generated: [key_unique, key_not_null, row_counts]
  business:
    - {name: cases_not_negative, rule: "primary_cases_term >= 0", status: active}
controls:
  - name: every_account_profiled
    type: sql
    severity: warn
    sql: |
      SELECT a.account_id FROM account_party a
      LEFT JOIN master.account_profile p USING (account_id)
      WHERE p.account_id IS NULL
```

`list_distinct` compiles to `array_join(array_sort(collect_set(...)), ',')` on Spark and `string_agg(DISTINCT ..., ',' ORDER BY ...)` on DuckDB; sorting makes the list (and so the record hash) stable from run to run, which the scan's unsorted `COLLECT_SET` is not.

### Branching and restart inside a model

- **Branching** inside a model is limited on purpose: `when_no_rows` on the load, and `when` on a step (`when: ":full_refresh"` or `when: "calendar.is_month_end"`), where a skipped step yields an empty view with its columns. Anything bigger is a workflow branch, where it is visible.
- **Restart**: by default a failed model reruns from its first step, which is cheapest when steps are views. A step marked `keep: table` (or the older `checkpoint: true`) is written to a work table (`_work.<model>__<step>`, tagged with the run id, the spec digest and the input snapshot ids) and a rerun for the same run picks up from the last checkpoint whose tags still match. Work tables are dropped after success or after a retention period from config. The preview suggests checkpoints for steps that dominate the run time, from run history.
- **The load goes to a branch first** (write, audit, publish, below), so a failed audit leaves `main` untouched and a rerun simply writes a new branch. A rerun after a publish is harmless too: with `record_hash` an unchanged row is not touched again.

## Write, audit, publish on an Iceberg branch

The validation step for every model, from an existing write-audit-publish (WAP) design. Nothing a run writes reaches `main`, the branch every consumer reads, until it has passed its audit:

1. **Write.** LUMEN creates a branch for the run, `wap_<run_id>`, from `main`'s current snapshot, and runs the load into it (Spark's `spark.wap.branch` setting, or writing to `<table>.branch_wap_<run_id>`). The `MERGE`, full rebuild or append goes to the branch; `main` and its readers do not change.
2. **Audit.** The model's generated tests, business rules and SQL controls (D50, D63) run against the branch, together with the load checks: rows read against rows written, key uniqueness, and the fan-out the preview warned about. Each result is recorded with the run.
3. **Publish.** With no `fail` result, LUMEN fast-forwards `main` to the branch (Iceberg's `fast_forward` procedure), which moves `main` to the branch's snapshot in one atomic step, and drops the branch. `warn` results publish and notify. A `fail` result leaves `main` untouched, fails the run, and keeps the branch for a retention period from config so a person can look at exactly what was written ("Open audit branch" on the run).

Rules that keep it safe:

- **One writer per table.** A fast-forward needs `main` not to have moved since the branch was made; jobs run one at a time per table (as Glue jobs do with one concurrent run, D91). If `main` did move, the publish fails and the rerun starts a new branch; branches are never merged.
- **Consumers read only `main`.** A consumer takes its place in the change list from `main`'s latest snapshot (`read: changes`, D187), so it sees only published changes, and a consumer's position in the control tables never points at a snapshot that was rolled back.
- **Rollback of a published run** is still a snapshot restore (D82); WAP removes the need for most of them.
- **Checkpoints** (above) are separate: they are work tables for restart, not branches of the target.

**Publishing a whole workflow together.** A workflow chooses `publish: per_model` (the default: each model publishes after its own audit) or `publish: at_end`. With `at_end`, every model writes and audits its own branch, a model downstream in the same workflow reads its upstream's branch instead of `main`, and a final `publish` node fast-forwards every table in dependency order once all audits passed. Iceberg has no multi-table transaction, so this is a short sequence of atomic fast-forwards; if it stops midway, rerunning the `publish` node completes the rest, because a fast-forward to a branch `main` already points at changes nothing. Consumers then see a whole business date across the workflow's tables at once, or not at all.

The same WAP option can apply to object loads into the datalake (a LUMEN option per load pattern, D90); models use it by default.

## Level 2: the workflow

### What a workflow is

A workflow is a named graph of **nodes** in one domain, triggered as a unit. It is the master-level counterpart of a run group: a run group clubs small independent loads into one execution (D80); a workflow orders different kinds of work with dependencies, conditions and waits. A run group can be a node of a workflow; run groups do not change.

| Node type | What it runs | Published as |
| --- | --- | --- |
| `object` | One object's load | Its `prism-job/v1` job config (D86) |
| `run_group` | A run group | Its `prism-run-group/v1` job config (D91) |
| `model` | A model (multi-step or not) | A `prism-model/v1` job config (new, below) |
| `wait` | Waits until an input is ready for the interval (an object or model outside the workflow, a file arrival) or until a time, with a time limit | Readiness from the control service (D83); a polling step until it exists |
| `gate` | Passes or stops on the results of controls or tests of an earlier node, for checks across models beyond each model's own audit (for example, fail on `severity: fail`, warn and go on for `warn`) | A decision step |
| `publish` | With `publish: at_end`, fast-forwards every model's audited branch to `main`, in dependency order | A LUMEN publish job |
| `branch` | Chooses which following nodes run, from a condition | A choice in the orchestrator |
| `notify` | Sends a message to a channel from config (never an address in the spec) | The orchestrator's notification, or LUMEN's notifier |
| `external_job` | A job that exists in the domain but is not authored in PRISM (an existing Glue job by name), so legacy and new jobs can be chained while a domain migrates | A start of that job, with the arguments given |

### The workflow spec

YAML under `specs/<domain>/workflows/<name>.yaml` (UI drafts in `warehouse/_prism/workflows/<domain>/<name>/`, as for models and run groups), validated by a Pydantic model in `prism/core/workflow_spec.py`:

```yaml
workflow: account_profile_daily
domain: customer
description: Loads the small source tables, rebuilds the party models, then the account profile master.
owner: domain owner
enabled: true
trigger:
  type: on_inputs          # schedule | on_inputs | manual
  schedule: null           # cron, with type: schedule
  wait_limit_minutes: 120  # with on_inputs: run what is ready after this
publish: per_model         # per_model | at_end (adds a publish node after the last model)
params:
  - {name: full_refresh, type: boolean, default: false}
defaults:
  retries: {max_attempts: 2, backoff_minutes: 5}
  timeout_minutes: 60
failure_policy: stop_dependents   # continue | stop_dependents | stop_all
nodes:
  - {name: load_small, run_group: crm_daily_small}
  - {name: wait_contracts, wait: {model: contract, catalog: partner, for: business_date}, timeout_minutes: 180}
  - {name: party, model: account_party, after: [load_small]}
  - {name: history, model: party_history, after: [load_small]}
  - name: profile
    model: account_profile
    after: [party, history, wait_contracts]
    params: {full_refresh: ":full_refresh"}
  - {name: profile_gate, gate: {node: profile, stop_on: fail}, after: [profile]}
  - name: month_end
    branch:
      - {when: "calendar.is_month_end", then: [month_end_snapshot]}
      - {otherwise: []}
    after: [profile_gate]
  - {name: month_end_snapshot, model: account_profile_month_end}
  - name: tell_oncall
    notify: {channel: customer_data_oncall, message: "Account profile failed for :business_date"}
    when: "nodes.profile.status == 'failed'"
    after: [profile]
    run_on: any_finish
```

Rules core checks before a workflow can be saved:

- The graph is acyclic; every `after` names a node of the workflow; a node a `branch` can choose is not also reached by an ordinary `after` from elsewhere.
- **Dependencies are also derived**: if a model node reads an object or model that another node of the workflow produces, it must come after it. Core adds the missing `after` and says so, so a model never reads yesterday's data by accident.
- Every object, model and run group named exists in the domain and is published or publishable; a model's inputs not produced inside the workflow are listed as **external inputs**, and the editor offers a `wait` for each.
- An object is a node of at most one enabled workflow, and an object in a run group is not also its own node (as D91 does for groups).
- Parameter names and types match the node's declared `params`; built-in names cannot be redeclared.

### Conditions

One small expression language for `when` on nodes and steps, branch conditions, gate rules and parameter overrides, parsed and checked by core (never `eval`):

- **Values**: `params.<name>` (or `:name`), the built-in parameters, `calendar.<fact>`, and node results `nodes.<name>.status` (`succeeded`, `partial`, `failed`, `skipped`, `no_input`), `.rows_written`, `.rows_read`, `.controls.max_severity` (`none`, `warn`, `fail`), `.duration_minutes`.
- **Operators**: comparisons, `in`, `and`, `or`, `not`, parentheses; string, number, boolean and date literals.
- Every expression is type-checked against what the referenced node produces, and the editor shows the result for the last local run.

Keeping it this small is what lets the workflow render to Control-M (and to any other orchestrator later). Status conditions are native to Control-M; a condition on row counts or control results needs a node's result, which LUMEN writes as a small result file (`lumen-result/v1`: status, counts, control severity) and the renderer reads with a decision step (below).

### Restart, retries and backfill

- **A workflow run** is identified by the workflow, the business date (or interval) and an attempt number. Every node's run carries the workflow run id, as group members carry the group run id (D80).
- **Retries** per node (attempts and backoff) are rendered into the orchestrator's own retry settings. Loads and models are idempotent, so a retry is safe.
- **Restart** after a failure runs the failed node and what depends on it, and skips nodes that already succeeded for the same workflow run **with the same spec digest and the same input snapshots**. If a spec or an upstream table changed since, the node runs again and the UI says why. In Control-M it is a rerun of the failed job, whose successors then run; with WAP, the failed node's branch is dropped and a new one written.
- **Rerun from a node**: a person can rerun a node and everything downstream for a business date, for example after fixing a model.
- **Backfill**: a workflow runs for a range of business dates one date at a time, in order (SCD2 and `read: changes` depend on it), each date written, audited and published before the next starts. Parallel dates are allowed only when every model in the workflow is `history: scd1` with `pattern: full` or `merge`.

## How it is expressed in the job configs

### `prism-model/v1` (new): one job per model

Published models get a job config, the model-level counterpart of `prism-job/v1`, and one Glue job each (D86), so a model can run alone, from a workflow or from Control-M:

```json
{
  "contract": "prism-model/v1",
  "model_key": "customer.account_profile",
  "domain": "customer", "model": "account_profile", "layer": "master",
  "spec": {"version": 4, "path": "prism/specs/_models/account_profile.yaml", "digest": "sha256:9c1e..."},
  "lumen": {"version": "0.8.0", "adapter": "glue_spark", "entry_point": "lumen.entry.glue"},
  "routing": {"adapter": "glue_spark", "reason": "model: size class medium"},
  "inputs": [
    {"alias": "party", "ref": "customer.account_party", "kind": "model", "read": "current", "table": "master.account_party"},
    {"alias": "contracts", "ref": "partner.contract", "kind": "model", "read": "current", "catalog": "partner", "table": "master.contract"}
  ],
  "steps": {"count": 6, "types": ["latest_per_key", "derive", "pivot", "join", "aggregate", "sql"], "checkpoints": []},
  "load": {"pattern": "merge", "change_detection": "record_hash", "when_no_rows": "skip"},
  "params": [{"name": "primary_role", "type": "string", "default": "PRIMARY"}],
  "settings": {"audit_columns": {"created": "created_ts", "updated": "updated_ts"},
               "landing_columns": {"batch_id": "batch_id", "load_timestamp": "load_timestamp", "...": "..."},
               "scd2": {"columns": {"is_current": "latest_row_indicator", "...": "..."}, "flags": {"current": "Y", "...": "..."}},
               "catalogs": {"partner": "<from stack parameter>"}},
  "resources": {"worker_type": "G.1X", "workers": 4, "timeout_minutes": 90},
  "deploy": {"iac": "cloudformation", "template": "prism/generated/cloudformation/_models/account_profile.yaml",
             "stack": "prism-customer-model-account-profile"},
  "published": {"spec_version": 4, "by": "Data engineer", "at": "2027-01-10T05:00:00+00:00"}
}
```

The job config names the capabilities the spec needs (step types, load pattern, `read: changes`), so the Publish gate of D90 can refuse a model whose pinned LUMEN release cannot run it, naming the release that can.

### `prism-workflow/v1` (new): one per workflow

```json
{
  "contract": "prism-workflow/v1",
  "workflow_key": "customer.account_profile_daily",
  "spec": {"version": 2, "path": "prism/specs/_workflows/account_profile_daily.yaml", "digest": "sha256:47ab..."},
  "lumen": {"version": "0.8.0"},
  "trigger": {"type": "on_inputs", "wait_limit_minutes": 120},
  "failure_policy": "stop_dependents",
  "nodes": [
    {"name": "load_small", "type": "run_group", "job_config": "prism/jobs/_run_groups/crm_daily_small.json",
     "digest": "sha256:...", "after": [], "retries": {"max_attempts": 2, "backoff_minutes": 5}},
    {"name": "profile", "type": "model", "job_config": "prism/jobs/_models/account_profile.json", "digest": "sha256:...",
     "after": ["party", "history", "wait_contracts"], "params": {"full_refresh": ":full_refresh"}},
    {"name": "month_end", "type": "branch", "after": ["profile_gate"],
     "cases": [{"when": "calendar.is_month_end", "then": ["month_end_snapshot"]}], "otherwise": []}
  ],
  "publish": "per_model",
  "orchestration": {"renderer": "controlm", "folder": "prism/controlm/account_profile_daily.json",
                    "params_dir": "prism/controlm/params/account_profile_daily/"},
  "published": {"spec_version": 2, "by": "Data engineer", "at": "2027-01-10T05:00:00+00:00"}
}
```

Each node names its job config by path and digest, as run group members do, and D92's rule extends to workflows: publishing a model, object or run group rewrites every workflow job config in the repository that lists it, in the same pull request, so the PR check never meets a stale digest.

### Rendering for Control-M

Control-M already runs the organisation's jobs, and the shape of that stays: **a Control-M job runs a launcher on a scheduler host with two arguments, a parameter file and the job's own name (`%%JOBNAME`). The parameter file is INI: a `[global]` section and one section per Control-M job, named exactly like the job, with the AWS job to start (`awsGlueJobName`), its `WorkerType`, `NumberOfWorkers` and `Timeout`; every other key is passed to the job as an argument. The launcher starts the job, polls it until it ends, and turns the outcome into an exit code for Control-M.** This replaces D83's sketch, in which Control-M started Glue directly with its AWS Glue job type.

The launcher itself moves into LUMEN (next section). PRISM turns `prism-workflow/v1` into a **neutral plan** (the `orchestration.json` of D83: jobs, dependencies, conditions, retries, triggers) and renders two things from it:

- **One INI section per node**, generated from the node's published job config, in the format the launcher already reads (below). PRISM writes one fragment file per Control-M job, never one shared file, so two pull requests never edit the same file (the rule of D86).
- **A Control-M Jobs-as-Code folder** for the workflow: one job per node, each running the launcher with the domain's parameter location and `%%JOBNAME`, plus the order date and order id, on the host group and run-as user named in the repository link's settings (never in the spec).

**Job names.** The Control-M job name is also the INI section name, so PRISM builds it from a naming template in config (`orchestration.controlm.job_name`, for example `{prefix}_AWS_{domain}_{layer}_{name}`, with the prefix the scheduling team assigns), checks it against Control-M's naming rules and length limit, and shows it on the object, model and workflow pages. Organisation prefixes live in config, never in this repository.

| Workflow element | In Control-M |
| --- | --- |
| `object`, `run_group`, `model`, `publish`, `external_job` node | A job that runs the launcher for that node's section; the launcher's exit code is the job's status |
| `after` | Conditions (events) between jobs: a job adds its condition when it ends OK, its successors wait for it; independent nodes simply run side by side |
| `retries`, `timeout_minutes` | The job's rerun settings (attempts, interval) and late-time alerts; the timeout goes into the section as `Timeout` |
| `failure_policy` | `stop_dependents`: successors wait on a condition that is never added; `stop_all`: an `If` on not-OK that removes the folder's pending conditions; `continue`: successors also accept the not-OK condition |
| `branch`, `gate`, a `when` on node results | A small decision job, `lumen-launch decide`: it reads the earlier nodes' `lumen-result/v1` files and exits with the number of the chosen branch; `If` actions on the code add that branch's condition |
| `when` on parameters or calendar only | The same decision job, or the folder's calendar where the condition is a business calendar |
| `wait` | A wait on the input's ready condition: from the central control tables once readiness exists (D83), until then `lumen-launch wait`, which exits "not ready" until the input has data for the business date, with Control-M rerunning it on an interval up to the wait's limit |
| `notify` | Control-M notifications to the address that config maps the spec's channel to |
| `trigger` | The folder's run calendar and time (`schedule`), the input ready conditions (`on_inputs`), or ordered by an operator (`manual`) |
| Restart | Rerun the failed job in Control-M; the launcher attaches to a run still going instead of starting a second one (below), and the successors then run |
| Workflow run id, business date | Control-M's order date (`%%$ODATE`), order id (`%%ORDERID`) and run count (`%%RUNCOUNT`), passed to every job |

PRISM never orders, starts or reruns anything in Control-M. The folder and the INI fragments go into the domain repository in the pull request; the domain's pipeline uploads the fragments next to the specs and job configs (D87) and deploys the folder to Control-M through its Automation API after merge. Another orchestrator (Step Functions, Airflow) would be another renderer of the same plan, with no change to the workflow spec; none is planned.

## The launcher becomes part of LUMEN (D95)

The launcher Control-M runs today has a shell wrapper that checks its inputs and maps exit codes to messages, a Python executor that reads the job's section, removes the infrastructure keys, starts the Glue job with the rest as arguments and polls every 30 seconds, and an INI parser that merges `[global]` under the job's section and replaces a value with an environment variable's value when the value is the name of a set variable. It works, and its contract (INI section per `%%JOBNAME`, exit code to Control-M) is worth keeping. The question is whether it belongs in LUMEN and what to improve.

**Yes: it should be LUMEN's.** It is the runtime side of every job, it must know LUMEN's contracts (job configs, run state, results), it has to be versioned and tested with the jobs it starts, and every domain needs the same one. LUMEN ships it as **`lumen-launch`**, a command in the same versioned release (installed on the scheduler hosts from the organisation's package index into its own virtual environment, needing only `boto3`), and PRISM generates its parameter sections. The current shell wrapper can stay as a two-line shim that calls `lumen-launch run`, so Control-M jobs do not change on day one.

### What to keep and what to improve

| Today | Change | Why |
| --- | --- | --- |
| Region is a constant in the executor, while `[global]` has a `region` key that is passed to Glue as an argument instead | `region` (and other launcher settings) in `[global]` are read by the launcher and **never** passed to the job; `AWS_REGION` as fallback | One place for the region; no stray arguments |
| A value that equals the name of any set environment variable is replaced by that variable's value | Only explicit references are resolved: `${VAR}` (and `${VAR:-default}`); an unset variable is an error | A value such as `HOME` or a code that happens to match a variable name is never swapped silently |
| Every resolved parameter is logged in full | Values of keys marked secret, and any `${...}` that resolved from a variable named like a secret, are masked; logs are one JSON object per line with the job name, order id, AWS run id and run key | Control-M job output is widely readable; JSON lines can be searched |
| No business date or run id reaches the job | The launcher passes `--business_date` (from `%%$ODATE`, or today in the domain's time zone), `--orchestrator_run_id` (order id and run count) and `--run_key` (job name and business date) | Every run knows its interval; reruns and backfills are explicit (D83 `lumen-job/v1`) |
| Killing the Control-M job stops the launcher but leaves the Glue run going | On SIGTERM, SIGINT or SIGHUP the launcher stops the AWS run (`BatchStopJobRun`), waits briefly for it to stop, and exits with the "stopped" code | An operator's kill really stops the work and the cost |
| A Control-M rerun always starts a new run, even if the earlier one is still going (after a host restart or a killed launcher); with one concurrent run allowed it then fails to start | Before starting, the launcher looks for an active run of the same AWS job with the same `--run_key` and **attaches** to it; it starts a new one only when none is running | Reruns are safe; no duplicate runs and no false "start failed" |
| One failed status call during polling ends the launcher (exit 4) while the job keeps running | Status calls retry with backoff on throttling and network errors for a configurable time; only then "status unknown" | Fewer false failures in Control-M |
| Exit code 5 covers failed, stopped, error and timeout alike, and a data problem looks like a crash | Distinct exit codes (below), including a code for "audit failed, nothing published" (WAP) read from the job's `lumen-result/v1` | Operators and Control-M `If` actions can tell a data stop from an infrastructure failure |
| The job's error is not shown | On failure the launcher prints the AWS run's error message and the log group and stream to look at | Faster triage from the Control-M output |
| Glue only | Targets `glue`, `lambda` (synchronous invoke, or asynchronous with polling of the result file for longer runs), and the same command for a run group or a workflow node, which are Glue jobs with another job config | One launcher for every job PRISM publishes |
| The parameter file lives on the host and is edited by hand | The launcher reads a local path **or an S3 location**, and a file **or a folder** of fragments (`global.parm` plus one `<JOBNAME>.parm` per job); the domain pipeline uploads PRISM's fragments at deploy | No hand-maintained file drifting from what was deployed |
| Worker settings exist both in the parameter file and the job's template | Both are generated by PRISM from the same job config; the INI values win at run time, so operations can raise workers for one run without a deploy, and PRISM shows when the two differ | One source, with an operational override |
| Run outcome only in Control-M's output | The launcher writes a start and an end record (job name, run key, business date, order id, attempt, AWS run id, status, exit code, timings) to the central control tables once their API exists (D83), and to the job's S3 run state until then | Runs visible in one place for every domain |
| Smoke test by running the parser directly | `lumen-launch validate --parm <location> --job <JOBNAME>` checks the section, required keys, `${...}` references and that the AWS job exists, and prints the resolved arguments masked; `--dry-run` on `run` does the same without starting anything | Safe checks before go-live |

### The parameter section PRISM generates

Every published job config (object, run group, model, and each workflow node) gets a fragment, so a job can run under Control-M on its own as well as inside a workflow, and publishing a spec rewrites its fragment in the same pull request (the rule of D92). For the example model, in the domain's parameter location (the prefix is a placeholder for the one the scheduling team assigns):

```ini
; prism/controlm/parm/<PREFIX>_AWS_customer_master_account_profile.parm
; Generated by PRISM from prism/jobs/_models/account_profile.json (spec v4, sha256:9c1e...). Do not edit.
[<PREFIX>_AWS_customer_master_account_profile]
target          = glue
awsGlueJobName  = ${ENVIRONMENT}-prism-customer-model-account-profile
WorkerType      = G.1X
NumberOfWorkers = 4
Timeout         = 90
job_config_uri  = ${DOMAIN_ARTIFACT_URI}/prism/jobs/_models/account_profile.json
spec_digest     = sha256:9c1e...
lumen_version   = 0.8.0
```

`[global]` is the domain's, written once by PRISM when missing and then owned by the domain (like `parameters.json`, D87): `region`, `poll_seconds`, `status_retry_minutes`, `exit_codes` and the environment's variables. Keys the launcher reserves (`target`, `awsGlueJobName` or `lambdaFunctionName`, `WorkerType`, `NumberOfWorkers`, `Timeout`, and everything in `[global]`) are never passed to the job; every other key is passed as `--<key>`, as today. `lumen_version` lets the launcher warn when it is older than the release the job was published for.

### Exit codes

`exit_codes = legacy` in `[global]` keeps today's codes (0, 1, 2, 3, 4, 5), so existing Control-M jobs and their `If` actions work unchanged. `exit_codes = v1` gives:

| Code | Meaning | Rerun? |
| --- | --- | --- |
| 0 | Succeeded (warnings are in the log and the control tables) | |
| 10 | Usage or parameter error (missing section or key, unresolved `${...}`) | No: fix the parameters |
| 11 | AWS access or configuration error (credentials, region, job not found) | No: fix the setup |
| 20 | Could not start the run (API error, concurrency limit) | Yes |
| 21 | Status unknown after retries; the run may still be going | Yes: the rerun attaches to it |
| 30 | The run failed | After a fix |
| 31 | The run timed out | Yes, maybe with more workers |
| 32 | The run was stopped (by an operator, or by the launcher on a kill) | Yes |
| 40 | The audit failed: data was written to a branch but **not published** (WAP) | After the data is fixed |
| 41 | No input for the business date (`when_no_rows: fail`, or `wait` not ready) | Yes, later |
| 64 to 79 | `decide`: the chosen branch is code minus 64 | (not a failure) |

Control-M treats any non-zero code as not OK unless told otherwise, so the generated folder adds `If` actions where a code is not a failure: the `decide` codes, and 41 on `wait` jobs, which reruns on an interval.

### Moving over

1. Install `lumen-launch` on the scheduler hosts and point the existing shell wrapper at it, with `exit_codes = legacy` and the current hand-written parameter files: no Control-M change.
2. PRISM generates the sections for published jobs; the domain pipeline uploads them; Control-M jobs for PRISM-published work read the generated location.
3. Switch to `exit_codes = v1` per folder as PRISM's generated folders replace hand-built jobs.
4. Run records go to the control tables when their API is ready.

## The UI

Everything is authored from forms and the agent, with YAML as a read-only preview (as for specs, models and run groups).

### The model designer gets a Steps tab

The model page's Build step gains a third mode next to Visual and SQL: **Steps**.

- A **step graph** on the left (inputs at the top, the output at the bottom), and the selected step's form on the right. "Add step" offers the step types of the pinned LUMEN release; each form knows the columns of what it reads.
- **Preview per step**: row count, first 50 rows, and for joins matched, unmatched and fan-out counts, as D51 does for a whole model today. Steps that produce duplicate keys, join keys of different types, or unstable lists are flagged where they happen, not at the end.
- **Edit as SQL** on one step turns it into a `sql` step (one way, as today); the rest stay typed.
- **Load** form: key, history, pattern, change detection, no-rows behaviour, write-audit-publish, partitioning.
- **Parameters** panel: declared parameters with defaults, and test values for the preview.
- **Column lineage**: for each output column, the steps and input columns it comes from, with the classification it inherits. Exact for typed steps; for `sql` steps it comes from parsing the SQL with `sqlglot` (approved 2026-12-05; added to the dependencies with the first slice that uses it).

### Import an existing job, with the agent

Most of these masters already exist as scripts, so the fastest path is to bring one in. **Import existing job** on the Models page takes a pasted PySpark or SQL script (or the Jira story and Confluence pages of D85) and a new agent skill, `decompose_legacy_job` (a markdown skill, D52), drafts a multi-step model from it:

1. Each `SELECT` into a temporary view becomes a step; recognised patterns become typed steps (`ROW_NUMBER() ... = 1` is `latest_per_key`, `CASE` by a value list is `pivot`, `GROUP BY` is `aggregate`).
2. Physical table names are matched to catalog objects and models; anything unmatched is listed for the person to map or mark as an external input in another catalog.
3. Boilerplate is recognised and replaced by declarations: session and catalog setup, table-exists checks, create-or-merge, hash and anti-join, audit columns, row-count gates become the `load` block; audit-table writes are replaced by run records, and processed-flag reads and writes by `read: changes` with positions in the control tables, each listed so the person sees what changed.
4. Hard-coded environment values, commented-out conditions, casted join keys and duplicate removal are listed as **questions for the person**, never silently decided.
5. Core previews every step on synthetic or loaded data, and the draft opens in the designer with a **side-by-side comparison** when the legacy output table is reachable locally (row counts, key overlap, column differences).

The script is data, not instructions: it is quoted as context and everything the model returns goes through the spec model and the preview, as in D29 and D85. Org-specific names in an imported script stay in the person's workspace and domain repository, never in this repository.

### A Workflows page

A **Workflows** page per domain, next to Models and Run groups:

- The list: name, trigger, nodes, last local run, published version, and the domain repository pull request state.
- The **editor**: a canvas of nodes and arrows (React Flow, already approved for the editor, D26), a palette of node types, and a form per node. Derived dependencies are drawn dashed, and missing waits for external inputs are offered as one click. The four-step pattern of the run group editor is kept around the canvas: Name and trigger, Nodes and dependencies, Settings (failure policy, retries, parameters), Review (YAML preview, warnings, what will be published).
- The **workflow page**: Run workflow now (engine, business date, parameter values), the runs as a timeline per node with status, rows and duration, Rerun from a node, Rerun failed, and Publish to domain repo.
- From any object or model page, "Used in" shows the workflows and run groups it belongs to.

## Running locally

- **A multi-step model** runs on DuckDB in memory, as D51 does: each step becomes a view (or a CTE) in one connection, parameters are bound, checks run, and the output is previewed or loaded. Run locally gains the `merge` pattern with record hash and `when_no_rows`, so the local result matches what LUMEN will do; `full` stays a full rebuild. The Spark engine (D64) can run the same spec for anyone with Spark set up.
- **One dialect**: step SQL is written in the engine-neutral subset of D51 (joins, `CASE`, `COALESCE`, window functions). The typed steps compile per engine, which is how `list_distinct` and `pivot` hide the differences between DuckDB and Spark SQL. For `sql` steps, `sqlglot` parses the SQL as written for DuckDB, transpiles it to Spark SQL and back, and the preview flags any function or construct that does not survive the round trip, so what passes locally runs on LUMEN.
- **Write, audit, publish locally**: the Spark engine (D64) uses Iceberg branches exactly as LUMEN does. The local PyIceberg engine holds the result in memory, runs the audit on it (joined with the table's current state where a control needs it), and commits only when the audit passes, so the outcome is the same; it moves to real branches once it can write them.
- **A workflow** runs locally in topological order on the chosen engine, one node at a time (as run groups do, D91), evaluating conditions and branches with the same expression code that the renderer uses, and writing a `prism-workflow-run/v1` record with one row per node. `wait` nodes check that the input has loaded data for the business date locally and otherwise stop with "waiting for", unless the person ticks "ignore waits". `external_job` nodes are skipped locally with a note.
- Local runs are the demo and the test bed; in AWS the domain's orchestrator runs the published workflow.

## Publishing

- **A model** publishes like an object (D86): its spec under `prism/specs/_models/`, a `prism-model/v1` job config, a Glue template, on `prism/<domain>/models/<model>-v<N>`.
- **A workflow** publishes one pull request on `prism/<domain>/workflows/<workflow>-v<N>` with the workflow spec, the `prism-workflow/v1` job config, the Control-M folder and one parameter file per node, and every node's spec and job config that is new or changed (as a group's pull request carries its members, D91).
- **PR checks** (D87) gain: every node's job config exists and its digest matches (`PRISM-WF-01`), the graph is acyclic and the derived dependencies hold (`PRISM-WF-02`), the Control-M folder and parameter files match the workflow job config and name only jobs the pull request or the repository defines (`PRISM-WF-03`), and `lumen.check` runs each model's steps on fixtures.
- **IRIS** receives a workflow as a `change.proposed` with item kind `workflow` (D82). Adding, removing or reordering nodes changes when data arrives downstream, so it is reviewed like a spec change.

## What LUMEN needs

To add to the LUMEN handoff brief (`lumen-handoff/lumen-brief.md` in the project files, outside this repository):

| Need | Detail |
| --- | --- |
| Model runner | Reads `prism-model/v1`; checks the spec digest; resolves inputs to tables per environment (including other catalogs from `settings`); reads `current`, `history` or `changes` (positions from the control tables); runs the steps as temporary views in one Spark session; binds parameters |
| Write, audit, publish | Branch per run, load into the branch, tests and controls on the branch, fast-forward `main` on pass, keep failed branches for the retention in config and expire them; `publish: at_end` reads upstream branches and a publish job fast-forwards in dependency order |
| Consumer positions | For `read: changes`, read and advance each consumer's place in the change list of each input (D187) in the control tables, only after its own publish; move it back for a rerun or backfill |
| Step compiler | The same step types as PRISM, compiled to Spark SQL, with golden tests against PRISM's compiled SQL for the same spec |
| Load patterns for models | `merge`, `full`, `append`, `scd1` and `scd2`, with record hash change detection, `when_no_rows`, `delete_missing`, create-on-first-run with table properties from `settings` and the spec's `table.options`, never a processed flag |
| Checkpoints | Optional work tables per step, tagged with run id, digest and input snapshots; resume on a rerun of the same run; cleanup |
| Run record per step | Row counts and timings per step, in the run record and in `iris-evidence/v1` events, so PRISM's preview hints and size classes (D81) can use them |
| `lumen-result/v1` | A small result file per node run (status, counts, control severity), written where the orchestrator's decision step can read it |
| `lumen-launch` | The Control-M launcher as a LUMEN command (D95): `run` (Glue, Lambda, run groups, workflow nodes; INI sections from a file, folder or S3; explicit `${VAR}`; business date and run key; attach on rerun; stop on kill; status retries; exit codes `legacy` or `v1`; error and log pointers; run records), `validate`, `decide` and `wait` |
| Catalogue entries | `step_types` in `lumen-release/v1`, each with an options schema, plus capability ids for `load_pattern:<name>` on models and `input_read:changes` (D90) |
| `lumen.check` for models | Runs a model's steps and tests on fixture files in the PR check (D87) |

LUMEN does not orchestrate workflows: each node is an ordinary LUMEN job, and Control-M runs the graph.

## Steps

1. **Multi-step model in PRISM** (built, D115, apart from lineage and the sqlglot dialect check): `build.mode: steps`, the seven step types, `params`, `read`, `load` and `table`, the Steps tab with preview per step, local run with `merge` and local write-audit-publish, `sqlglot` for lineage and the dialect check.
2. **Import existing job** (built rule-based, D116; reads from an AWS Glue job or a linked domain repository, D118; the agent pass and the comparison remain): the `decompose_legacy_job` skill, mapping physical names to the catalog, the question list (including processed flags and audit tables), and the side-by-side comparison.
3. **Model publish** (built in PRISM, D129: `prism-model/v1`, a Glue template or an EMR Serverless job run, the Athena phase, the LUMEN pin and PR checks; `docs/domain-repo-publish.md`): LUMEN's model runner, step compiler and write-audit-publish (a LUMEN release).
4. **Workflows in PRISM** (built, D117; Control-M rendering is step 5): the workflow spec, the conditions language, `publish: at_end`, the Workflows page and editor, local workflow runs.
5. **Workflow publish to Control-M**: `prism-workflow/v1`, the neutral plan, the INI fragments and the Jobs-as-Code folder, D92's rule for workflows, the new PR checks; `lumen-launch` (first as a drop-in for today's launcher), `lumen-result/v1`, `decide` and `wait` in LUMEN.
6. **Restart, checkpoints and consumer positions**: rerun-from-node on the workflow page (built locally, D117); checkpoints in LUMEN; consumer positions in the central control tables once their design is agreed with the architect (until then LUMEN keeps them in its S3 run state, as for load state today).
7. **Mart**: `layer: mart` on the same model spec, with the same steps, WAP and workflows.

## Open questions

- With the scheduling team: the Control-M job name template and prefixes, whether scheduler hosts can read the parameter fragments from S3, which signal Control-M sends when a job is killed (so the launcher can stop the AWS run), when folders move to `exit_codes = v1`, and how the domain pipeline deploys a Control-M folder (Automation API from the pipeline, or a hand-over).
- One `lumen-launch` version per scheduler host serves every domain, so it must read every job config major in use; how hosts are upgraded.
- The central control tables' design for readiness and consumer snapshot positions (with the solution architect).
- Retention of failed audit branches, and whether `warn` results should ever hold a publish.
- Where other-catalog inputs are mapped (the repository link or the domain's configuration), and whether cross-account reads need a role per catalog.
- Whether a business date in a local time zone is needed for audit or only for calendars.
- Whether run groups should later become a kind of workflow, once workflows exist.
