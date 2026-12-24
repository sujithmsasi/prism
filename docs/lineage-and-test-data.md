# Lineage, test data and expected results (D101)

Status: column lineage for objects and models is built (D193). The lineage file in the publish pull request, the check `PRISM-LIN-01`, the assistant's answers, test data and expected results are still a plan.

Three pieces that share one idea: PRISM already knows, from the specs, where every column comes from and what every load must do, so it can draw the lineage, generate the data that tests the loads, and hold the expected results that prove the business logic.

1. **Column-level lineage** across landing, staging, datalake, base and master, worked out from object specs (no parsing needed) and from model SQL with `sqlglot` (approved, D94).
2. **Test data for the datalake**: synthetic source files, written from a short scenario per object, that cover every CDC operation and every SCD2 edge case, together with the datalake state the load must end in.
3. **Expected target data for base and master**: examples written from the stated business logic ("given these input rows, expect these output rows"), kept on the model spec and run in the pull request check, so a model that passes its generic tests but gets the logic wrong is caught.

Ingestion comes first (decided 2026-12-06): pieces 1 and 2 can be built now; piece 3 waits until base and master build resumes, and its format is fixed here so that the agent, the UI and LUMEN can plan for it.

## The short answer

| | What it gives | Where it lives | Built when |
| --- | --- | --- | --- |
| Lineage | A column graph from source file column to master column, with the expression on each edge; impact of a change before it is published | Computed in `prism/core/lineage.py`; shown on the Lineage page (the "Soon" item in the side bar); written as `prism-lineage/v1` with every publish | Now (objects), with models as they are built |
| Datalake test data | Landing files for any source type from a `prism-scenario/v1` file, plus the expected datalake rows and run counts, computed by an independent reference model | Object page > **Test data** tab; `prism testdata` on the command line; saved as fixtures under `prism/fixtures/<system>/<object>/` in the domain repository | Now |
| Expected model results | `tests.examples` on a model spec: given input rows, optional existing target rows and parameters, and the expected output rows | The model spec (so the digest and IRIS see a change to the expected results); large examples in `prism/fixtures/_models/<model>/` | With base and master |

All three feed the pull request check that D87 already defined (`data_tests`, run by `lumen.check` on `prism/fixtures/...`), and nothing in them needs data from a real system.

## Part 1: column-level lineage

What was built differs from this plan in three places (D193):
- The graph is worked out when it is asked for, from the published specs. It is not kept beside each spec version.
- PRISM walks the SQL itself, one step at a time, after `sqlglot` has given every column its table. It does not use `sqlglot.lineage`, which leaves out the columns that decide rows.
- A table address is `<domain>.<name>@<layer>`, without the source system.

### What it covers

Every edge in the graph links one column to another and says how:

| Edge kind | Meaning | Example |
| --- | --- | --- |
| `copy` | The value passes through unchanged | datalake `amount` → base `amount` |
| `rename` | Same value, new name | landing `Gross Debit (GC)` → staging `gross_debit_gc` |
| `cast` | Same value, new type | staging string → `decimal(18,2)` |
| `transform` | An expression over one or more columns (the expression is kept on the edge) | `CASE WHEN txn.transaction_type = 'refund' THEN -txn.amount ELSE txn.amount END` → `signed_amount` |
| `aggregate` | An aggregate or window function | `SUM(amount)` → `total_amount` |
| `system` | Written by PRISM or LUMEN, not by the source | `record_hash` from the business columns; `op_type` from the CDC operation column; `record_effective_date` from `datalake.effective_date` |
| `filter`, `join_key`, `group_by`, `order` | The column does not flow into the output, but decides which rows appear or how they combine | `txn.status` in a `WHERE`; `pan.pan_id` in a join |

The last row matters for impact: dropping a column used only in a join changes every output row, though no output column copies it. Influence edges are recorded per model (the model depends on the column), not per output column.

Nodes are named the way the catalog names them: `domain.system.object` at a layer (`finance_accounting.fin.payment_in_transit@datalake`) and `domain.model` for models, each with its columns. The graph is per domain, and a node from another domain (a master that reads another domain's master, as in the scanned job behind D94) is an **external** node: named, with columns when the catalog knows them, marked "outside this domain".

### Objects: from the spec, no parsing

An object spec already says everything:

- **Source to staging**: each `columns[]` entry has `source` (the file header, JDBC column or CDC column) and `name` and `type`, so the edge is `copy`, `rename` or `cast` (both, when both change: one edge of kind `cast` with the rename noted).
- **Staging to datalake**: business columns are `copy`. The system columns get `system` edges: `record_hash` from every business column except those under `header_prefix` (D61), `op_type` from `op_column` with the `op_values` mapping, `record_effective_date` from arrival, business date, a column or the file name (D59), `etl_business_date` from the run. The landing columns `batch_id`, `load_timestamp`, `source_file` and `schema_version` have no upstream column; they point at the run.
- **Datalake to a 1:1 base** (`base.enabled`, D71): `copy`, plus `created_ts` and `updated_ts` as `system`.

Because this needs no SQL, object lineage is exact and is built first.

### Models: `sqlglot`

A model's build is SQL (mode `sql`), a mapping that compiles to SQL (mode `mapping`, D50), or steps that each compile to one `SELECT` (mode `steps`, D94). All three end as one statement: steps become CTEs in step order, so the output is one `WITH ... SELECT`.

1. **Schema.** PRISM builds a schema from the catalog: each input alias with its columns and types (datalake columns, or another model's output columns). With the schema, `sqlglot` qualifies every column and expands `SELECT *`.
2. **Value lineage.** For each output column, `sqlglot.lineage.lineage(column, sql, schema=..., dialect="duckdb")` returns a tree that walks back through CTEs to input columns. Tried with `sqlglot` 30 on a CTE with `SELECT txn.*` and a `CASE`: it traced `signed_amount` to `txn.amount` and `txn.transaction_type` through the CTE. PRISM maps each alias back to its input `ref`, so the edge ends at the catalog column, and sets the edge kind from the expression at the top of the tree (a bare column is `copy` or `rename`, a `CAST` is `cast`, an aggregate or window function is `aggregate`, anything else is `transform` with its SQL kept).
3. **Influence edges.** PRISM walks the qualified statement's scopes and collects the columns in `WHERE`, `JOIN ... ON`, `GROUP BY`, `HAVING`, `QUALIFY` and window `PARTITION BY`/`ORDER BY`, as `filter`, `join_key`, `group_by` and `order` edges.
4. **Typed steps** compile with lineage known in advance (a `latest_per_key` step copies every column and adds `order` edges; a `pivot` step names which value produced each column), so the typed steps of D94 give lineage without parsing, as that doc promised.

What cannot be resolved is marked, not guessed: a column from a UDF, a `sql` step that selects `*` from an input the catalog has no columns for, or SQL that does not parse. The edge becomes `unknown` with the reason, the model still saves, and the Lineage page shows the gap.

The pinned range in `pyproject.toml` is `sqlglot>=25`; lineage needs only the `sqlglot.lineage` and `sqlglot.optimizer` modules already in that package, so there is **no new dependency**. Golden tests pin the lineage of the seeded models (`card_transaction`, `settlement_entry`) so a `sqlglot` upgrade that changes results is noticed.

### Imported Glue scripts

Importing an existing Glue script must be supported, for master and sometimes for complex base tables. Lineage follows the import, it does not try to read PySpark directly:

- The **Import existing job** agent (D94) turns the script into steps first. `spark.sql("...")` strings become `sql` steps (parsed with `dialect="spark"`, then transpiled as D94 describes); DataFrame calls (`join`, `withColumn`, `groupBy`) become typed steps or `sql` steps the agent writes.
- Lineage is then computed from the steps like any model. The Lineage page marks the model "imported: check the lineage" until a person approves the import, because the agent's translation is what is being traced.
- Physical table names in the script are mapped to catalog names during the import (D94), so the edges land on catalog nodes, not on hard-coded tables.

### When it is computed and where it goes

- **On save** of an object spec, a model or a run group: cheap (milliseconds for the seeded specs), kept in PRISM's metadata database beside the spec version, so the graph always matches the saved versions, draft or published.
- **On publish**: a `prism-lineage/v1` JSON file per job, under `prism/generated/lineage/<system>/<object>.json` or `.../_models/<model>.json`, in the same pull request as the spec. It holds the nodes and edges for that spec version and the spec digest. IRIS can then show the impact of a change on the pull request itself, and any catalog tool can read it later.
- **Export**: the same graph as OpenLineage's column lineage facet, written as JSON by PRISM (the format is a JSON schema, not a library), for a data catalog if the organisation picks one. Which catalog is an open question.

Lineage is design-time only. Which snapshot fed which run is runtime lineage, held in LUMEN's run records and the central control tables; PRISM gets nothing back from LUMEN (D83), and this plan does not change that.

### What people see

- **Lineage page** (the side bar item now marked "Soon"): a graph per domain, left to right by layer, grouped by source system as the navigation is (D30). Pick a dataset to see its columns; pick a column to highlight everything upstream and downstream, with the expression on each edge. Filters: one source system, one model, influence edges on or off.
- **Column panel** on the object editor and the model designer: "Used by" (downstream models and columns) and, for models, "Comes from".
- **Impact before a change.** Renaming, dropping or retyping a column in the editor, or a schema change found on load (`schema_change: stop_and_flag`), lists the models and columns that read it, with their owners. The publish preview shows the same list, and the pull request check gains `PRISM-LIN-01`: no model in the repository reads a column this pull request removes or renames, unless the same pull request changes that model too.
- **Sensitive column tags** (when the spec gains them) follow `copy`, `rename` and `cast` edges automatically; a `transform` edge carries the tag as "check", so the reviewer decides whether a hashed or aggregated column is still sensitive.
- **The agent** answers "where does `signed_amount` come from" or "what breaks if I drop `pan_id`" from the graph, through core (and so through the MCP server later), never by reading SQL itself.

## Part 2: test data for the datalake

### The idea

For each object, PRISM writes the landing files a source would send, from a short **scenario**, and writes, from the same scenario and without running the engine, what the datalake must contain afterwards. Running the real load on those files and comparing the result tests the spec, the engine (local or Spark), and later LUMEN on AWS, against the same expected answer.

The expected answer comes from a small **reference model** in `prism/core/testdata/expected.py`, written from the rules in D58 to D61 (SCD2 versions, deletes as closed versions, sequence order and idempotency, before-images skipped, full-file closes missing keys, effective date sources) and sharing no code with the engines. Testing an engine against its own output would prove nothing; when the reference model and an engine disagree, a person decides which one is wrong and the other is fixed.

### The scenario

A `prism-scenario/v1` YAML file per object: the batches in arrival order, and what happens to which keys in each. Values are filled from the spec unless the scenario sets them.

```yaml
scenario: standard_edge_cases
object: payment_in_transit
seed: 7
batches:
  - name: day1
    arrives: 2026-11-29T08:00:00Z
    business_date: 2026-11-29
    events:
      - insert: {keys: 8}                                   # eight new payments, values generated
  - name: day2
    arrives: 2026-11-30T08:00:00Z
    events:
      - update: {key: 1, set: {transit_status: in_transit}}
      - update: {key: 1, set: {transit_status: settled}}   # two changes to one key in one file
      - update: {key: 2, set: {}}                          # only the CDC header changes: no new version
      - delete: {key: 3}
      - insert: {key: 9}
      - insert: {key: 10}
      - update: {key: 10, set: {amount: "1500.00"}}        # inserted and changed in the same file
  - name: day2_resent
    resend: day2                                           # the same file again: nothing changes
  - name: day3_late
    events:
      - update: {key: 4, set: {transit_status: returned}, sequence: before day2}  # arrives late, older sequence
      - insert: {key: 3}                                   # a deleted key comes back
```

The default scenario for an object is generated from its spec (source type, `load_mode`, `datalake.history`, `effective_date`, key), so every object has one with no typing; people add events or whole scenarios on the Test data tab, and the agent can draft extra ones from the object's business tests or its linked Jira story (D85), as YAML for review.

### Edge cases covered

Each case names the source types it applies to and what the expected datalake shows. The generated default scenario includes every case that applies to the object.

| Case | Applies to | Expected in the datalake |
| --- | --- | --- |
| New key | all | One current version (`latest_row_indicator` Y, `record_expiration_date` open end) |
| Changed row | all | Old version closed at the new version's `record_effective_date`, new current version |
| Unchanged row in a new batch | all | Skipped, no new version |
| Two changes to one key in one batch | CDC | Both versions, applied in `sequence_column` order; the first is closed by the second |
| Insert and update of one key in one batch | CDC | Two versions, the update current |
| Update that changes only CDC header columns | Qlik, DMS with a header prefix | No new version (header columns are out of the hash, D61) |
| Before-image row | Qlik | Skipped |
| Delete | CDC | Current version closed and kept as a closed tombstone version, `op_type` D |
| Key deleted, then inserted again | CDC | A new current version after the tombstone |
| Key missing from a full file | full-file objects, JDBC full extract | Current version closed (`datalake_deleted` in the run counts) |
| File sent again | all | Skipped as already loaded; with Reprocess (D44), loaded again and adds nothing |
| Change older than the current version, or than the delete of the key (late arrival) | CDC | Skipped, the sequence is at or below that one (D61, D205); counted as skipped |
| Two rows with the same key and sequence | CDC | The second is skipped (idempotent by sequence) |
| Same timestamp, no sequence | DMS without a change sequence | Ordered by file then row number, and flagged as a warning in the run (see DMS below) |
| Effective date from a column, the file name or the business date | per `effective_date` | Versions dated from that source, not from arrival |
| Null key, a required column empty, a value that does not parse | all | Row rejected by the generated tests, counted in the run, nothing written for it |
| New column, missing column, reordered columns | files, CDC | New or missing: the run stops and flags (`stop_and_flag`); reordered with a header: loads normally |
| Decimal edge values, negative amounts, timestamps across midnight UTC | all | Values exact, timestamps in UTC |
| Empty file (header only) | files, CDC | A run with zero rows, no error |
| Large file | all | Same expected rows; used to test the size routing below |

### Writers per source type

The scenario says what happens; a writer turns it into files in the source's own layout. Every value is synthetic (CLAUDE.md), generated per column from the spec's type and `required` flag, the column's description and accepted values, and, when the object has a sample profile, its shape only (lengths, null share, numeric ranges), never its values.

- **Files** (`file_csv`): headers from each column's `source` name, the spec's delimiter and quoting, one file per batch named to match `file_pattern`. `data/synthetic/generate.py` (the Adyen fixtures) becomes the first generated object, with its four fixtures as scenario batches.
- **CDC, Qlik Replicate**: the change-table layout of `data/synthetic/qlik_cdc.py`, generalised: `header__` columns, `header__change_seq` as commit time plus a 19-digit change number, a before-image ahead of each update with the same change number, `__ct` file names.
- **CDC, AWS DMS** (needed, and the next CDC tool to build): DMS writes an `Op` column (`I`, `U`, `D`) as the first column of change files, and full-load files (`LOAD00000001.csv`, ...) carry no `Op` unless the endpoint sets `IncludeOpForFullLoad`. The writer follows the endpoint settings that matter, read from the source system's settings: header row or not (`AddColumnName`), `Op` on full load, a commit timestamp column (`TimestampColumnName`), and a change sequence column added by a transformation rule (`AR_H_CHANGE_SEQ`). Without a sequence column, two changes to one key in the same second cannot be ordered from the data, which is why the scenario includes that case and the DMS onboarding form should recommend adding the sequence column. Full load then CDC is the standard DMS scenario: a `LOAD` file, then timestamped change files.
- **JDBC**: the scenario writes table states into the sample database (`data/synthetic/sample_db.py`): one state per batch for a full extract, rows with a moving watermark for an incremental extract, so the real extract code reads them.
- **Kafka and Salesforce**: later, when their engines exist (D53, D79).

### Size routing: Lambda for staging, Spark for the datalake

Qlik CDC files can use a split: Lambda lands and stages a file, and Spark loads heavy files into the datalake. The scenario has a `rows` setting per batch, so the same scenario produces a small file and a heavy one. The expected datalake is the same whichever route a file takes, so one fixture tests both routes and the threshold between them; a route that gives a different answer is a bug in that route. The routing itself belongs to the ingestion thread and to LUMEN (D81's size classes); this plan only makes sure the test data can exercise it.

### What is produced

For one scenario, under a folder per object:

```
prism/fixtures/<system>/<object>/
  scenario.yaml                    # prism-scenario/v1, the input of everything below
  landing/day1/payment_in_transit__ct_20261129T080000.csv
  landing/day2/...
  expected/datalake.csv            # every version, business columns + SCD2 columns + op_type
  expected/runs.json               # per batch: inserted, updated, skipped, closed, rejected, and stop_and_flag
```

Columns whose values differ on every run (`batch_id`, `load_timestamp`, `source_file`) are left out of `expected/datalake.csv`; `record_hash` is compared by recomputing it; the comparison matches rows on key plus `record_effective_date`.

### Where people use it

- **Test data tab** on the object page: the scenario (generated default, editable as a form or YAML), **Generate**, **Run** on the Local or Spark engine into a scratch namespace that never touches the object's own tables, and **Compare**: per batch, expected and actual counts, then a diff by key with the columns that differ. **Save as fixtures** keeps the folder with the spec, and Publish to domain repo (D86) writes it under `prism/fixtures/` in the same pull request.
- **Command line**: `python -m prism testdata generate --spec ... --scenario ... --out ...` and `python -m prism testdata check --spec ... --fixtures ... --engine local|spark`, for tests and for anyone without the UI.
- **The repository's own tests**: the seeded objects get scenarios, and the engine tests that today compare Local and Spark on the four Adyen fixtures (`tests/test_spark_engine.py`) also compare both with the reference model.

## Part 3: expected target data for base and master

### Why

A model can pass `key_unique`, `key_not_null`, `row_counts` and every SQL rule, and still get the business logic wrong: a refund not negated, a join that picks the wrong card, a latest-row rule ordered the wrong way. The only test that catches that is an expected result written from the business rule, independently of the SQL. These are example-based tests, in the style of the unit tests some SQL tools offer.

### The format: `tests.examples` on the model spec

```yaml
tests:
  examples:
    - name: refund_is_negative
      rule: "Refunds reduce the signed amount"          # the business rule this example shows, in words
      given:
        txn:                                              # input alias
          - {transaction_id: 1, transaction_type: payment, amount: "10.00", pan_id: 7}
          - {transaction_id: 2, transaction_type: refund,  amount: "4.00",  pan_id: 7}
        pan:
          - {pan_id: 7, pan_token: tok_a}
      params: {business_date: 2026-11-30}
      expect:
        match: exact                                      # exact: these rows and no others; contains: at least these
        rows:
          - {transaction_id: 1, signed_amount: "10.00", pan_token: tok_a}
          - {transaction_id: 2, signed_amount: "-4.00", pan_token: tok_a}
```

- **Only the columns that matter** are written. Every other input column is filled with a typed default by the same value generator as Part 2, so an example stays readable and does not break when an unrelated column is added.
- **`expect.rows`** compares only the columns listed, matched on the model's key; decimals exact, timestamps in UTC, nulls equal to nulls.
- **`existing`** (optional): target rows before the run, to test `load.pattern: merge`, SCD2 history and `delete_missing` (D94): given the existing table and the new inputs, the expected table afterwards, including `created_ts` kept and versions closed.
- **`step`** (optional, for `build.mode: steps`): the example checks one step's output instead of the model's, so a long master can be tested step by step.
- **`from_fixture`** (optional) instead of inline rows for an input: `{from_fixture: aps/onetimetransaction, as_of: day2}` uses the expected datalake of that object's scenario at a batch, which chains Part 2 into Part 3 and tests source file to master end to end.
- **`rows_file`** (optional): a path under `prism/fixtures/_models/<model>/` for an example too large to read inline (a CSV per input and one for the expected rows).

Examples live **on the spec** rather than only as files: they are the business logic stated as data, the reviewer reads them next to the SQL, the spec digest changes when an expected result changes, and IRIS therefore sees a change of expected behaviour as a change (D78). Large examples keep only their names and paths on the spec.

### Who writes the expected rows

- **A person**, in a grid on the model designer's Tests tab: pick inputs, type a few rows, type the rows expected. The grid knows the columns from the catalog and the output columns from the build.
- **The agent**, from the business logic: the model's stated requirements (the `agent` note on the spec), its business rules in words, and the linked Jira story and Confluence pages (D85). The agent proposes examples, one or more per rule, including the boundary cases a rule implies (a refund of zero, a card that is missing, two rows tied on the latest-row order). It writes the expected output **from the rule, not by running the model's SQL**: an expected result copied from the model's own output tests nothing. The skill (`propose_examples`, beside the model skills in `prism/core/model_skills/`) says this, and examples the agent writes are marked `status: to_confirm` until a person accepts them, as business rules are today (D50).
- **Snapshot of the current output**, only on request and labelled as such (`source: snapshot`): useful before refactoring a model, where the goal is "the same output as today", not "the right output".
- **Legacy parity for imported Glue jobs**: when a job is imported (D94), the legacy script and the imported model are run on the same synthetic inputs, the legacy script in the domain's non-production AWS account, and the legacy output becomes the expected result (`source: legacy_parity`). Differences are either bugs in the import or bugs in the legacy job, and the person decides which, row by row. Inputs and outputs stay synthetic; production data never goes into fixtures.

### How examples run

- **Locally**: each input alias becomes a DuckDB table from the given rows (completed with defaults), parameters are bound as D94 describes, the build runs (all steps, or up to `step`), the load pattern is applied to `existing` when given, and the result is compared. The Spark engine runs the same examples for anyone with Spark set up (D64). Running an example takes well under a second, so the designer reruns them on every change.
- **In the designer**: a Tests tab result per example (passed, failed with a row and column diff, or `to_confirm`), next to the generic tests and rules.
- **Coverage from lineage**: an output column with a `transform` or `aggregate` edge that no example lists in its expected rows is shown as "no example checks this column". This is the link between Part 1 and Part 3, and it tells the agent which examples to propose next.

## The pull request check

D87's checks workflow already runs `lumen.check --job-config ... --spec ... --fixtures <root>/fixtures/<system>/<object>/` and reports `data_tests.*` results (PRISM-DATA-01). This plan fills that folder and adds two kinds of result:

| Check | What it runs | Passes when |
| --- | --- | --- |
| `PRISM-DATA-01` (exists) | The spec's generated and business tests on the fixture files | As today |
| `PRISM-DATA-02` (new) | Every batch in `landing/`, in order, through LUMEN's real load into a scratch catalog | The datalake equals `expected/datalake.csv` and every batch's counts equal `expected/runs.json` |
| `PRISM-DATA-03` (new, with models) | Every `tests.examples` entry of a model spec | Every accepted example passes; `to_confirm` examples are reported, not failed |
| `PRISM-LIN-01` (new) | The lineage files in the repository | No model reads a column this pull request removes or renames, unless it is changed too |

Results go into `iris-evidence/v1` as today, so IRIS sees them on the release. A job pinned to a LUMEN release other than the one the workflow installed is `deferred`, as D96 set.

## What LUMEN needs

To add to the LUMEN handoff brief (`lumen-handoff/lumen-brief.md` in the project files):

| Need | Detail |
| --- | --- |
| `lumen.check` fixture runs | Load each batch under `landing/` in order into a scratch catalog with the real load code; compare with `expected/datalake.csv` and `expected/runs.json`; one result per batch and one for the final state |
| `lumen.check` model examples | Run `tests.examples` from a model spec on Spark, with defaults for unlisted columns, `existing`, `step` and `from_fixture`; the same comparison rules as PRISM |
| Comparison rules | Shared and written down: key match, listed columns only, exact decimals, UTC timestamps, null equals null, nondeterministic columns ignored, `record_hash` recomputed |
| Catalogue entries | `check:fixtures_v1` and `check:examples_v1` in `lumen-release/v1` (D90), so PRISM knows whether the pinned release can run them before it publishes fixtures that need them |

## Steps

1. **Object lineage**: `prism/core/lineage.py` for object specs, the column panel, impact on rename and drop in the editor. No new dependency. Built (D193).
2. **Model lineage**: `sqlglot` lineage for `sql` and `mapping` models, influence edges, golden tests on the seeded models, the Lineage page. Built (D193). Still to do: `prism-lineage/v1` in publish, `PRISM-LIN-01`.
3. **Scenario and reference model**: `prism-scenario/v1`, the reference model, writers for files and Qlik, the default scenario from a spec, the Test data tab and `prism testdata`.
4. **DMS and JDBC writers**: with the DMS connector work, the DMS writer and its endpoint settings; the JDBC writer on the sample database.
5. **Fixtures in publish**: Save as fixtures, fixtures in the publish pull request, `PRISM-DATA-02` once LUMEN's `lumen.check` runs fixtures.
6. **Model examples** (when base and master build resumes): `tests.examples` on the model spec, the grid, local runs, the `propose_examples` skill, lineage coverage, `PRISM-DATA-03`.
7. **Steps and imports**: examples per step, `existing` for merge and SCD2 masters, `from_fixture` chains, legacy parity for imported Glue jobs.

## Open questions

- Which data catalog, if any, should receive lineage (OpenLineage JSON is the proposed export), and whether the organisation already runs one.
- Whether sensitive column tags become part of the object spec, and who signs off a tag carried across a `transform` edge.
- For DMS: the organisation's endpoint settings (header row, `Op` on full load, timestamp column), and whether every task can add `AR_H_CHANGE_SEQ`.
- Whether legacy parity runs may use masked non-production data in the organisation's repository, where this prototype allows only synthetic data.
- Who owns the reference model once LUMEN has its own load tests: PRISM, LUMEN, or a shared package both test against.
