# Query panel, ingestion row filters and requirement-to-patch

Decision D102. The first part is built in this slice. The ingestion row filter and the requirement-to-patch flow are plans: the filter needs a LUMEN capability before a published spec can use it, and base and master builds are otherwise deferred (person's direction, 2026-12-06).

## Why

After a local run, people want to see the real output and test it against what they were asked for:
- an ingestion file should only pick up rows that match a condition,
- a base or master model's SQL needs checking against a requirement,
- a new requirement from a Jira story or a person changes an existing model, and the change needs proving on test data.

Each of these needs a way to query the local tables, and the assistant needs the same way to check its own suggestions.

## 1. Query panel (built)

**Query data** in the side bar (per domain), and **Query data** / **Open in query** on object pages, the Data tab, each run in the Runs tab, and model pages.

- **Table browser.** Every table of the domain's objects and models, grouped by layer: `staging.<table>`, `datalake.<table>`, an object's `base.<table>` once written (base is optional, D74), and `<layer>.<model>` for models (base or master). Each table shows its row count (from the Iceberg snapshot summary, no scan) and its columns with types. Tables that no run has written are listed as "no data". A filter box searches table and column names. Clicking a name inserts it into the editor; the play button runs `SELECT * … LIMIT 100`.
- **Editor.** One SQL statement in DuckDB's dialect. Ctrl+Enter runs it. **Format** uses the same sqlglot formatter as model SQL (D54). An object's own name works in place of its table name (`datalake.adyen_settlement_detail` for `datalake.fin_adyen_settlement_detail`), and a bare name works when only one layer has it; otherwise the error names the layers.
- **Starter queries.** From an object: its current datalake rows (`latest_row_indicator = 'Y'` when the datalake is SCD2). From a run: that batch's rows in staging (`WHERE batch_id = '…'`). From the Data tab: the layer shown. From a model: its table ordered by key. Starters run by themselves.
- **Results.** A sortable grid with column types, landing and audit columns tinted. A row limit of 50, 200 (default), 1,000 or 5,000; when more rows exist, the header says "First 200 of 1,234 rows" (the total is counted with a second query). Amounts stay exact (decimals as text) and timestamps are UTC. The rows shown can be downloaded as CSV. The header lists the tables read.
- **Saved queries.** Per object, per model, or for the whole domain, chosen in the Saved queries card (the page's object or model by default). Opening one loads and runs it; **Update** keeps its id. They live in the workspace (`warehouse/_prism/queries/<domain>.json`), not in the spec, follow an object when it is renamed, and must pass the same read-only check as a run. Promoting a saved query to a spec test is part of section 3.
- **Engines.** When the Spark engine is set up, a toggle switches between the local PyIceberg tables and the tables Spark wrote (D64); Spark tables are read without a JVM.

### Read-only, in layers

1. **One SELECT.** DuckDB's own parser must find exactly one statement and classify it as a SELECT (WITH, FROM-first, VALUES, DESCRIBE and SUMMARIZE count as SELECT). INSERT, UPDATE, DELETE, CREATE, DROP, COPY, ATTACH, PRAGMA, SET, EXPLAIN and CALL are refused before anything runs, with the statement type in the message.
2. **Copies in a throwaway connection.** Only the tables the query names (found with sqlglot) are read from Iceberg into memory and handed to a new in-memory DuckDB connection as views under their layer name. Nothing that connection does can reach the Iceberg files, the catalog or the workspace. If sqlglot cannot read a query DuckDB can, every table of the domain is made available.
3. **No files, no network.** `enable_external_access` is switched off and the configuration locked before the SQL runs, so `read_csv('/any/file')`, `read_parquet('s3://…')` or a later `SET` fail.
4. **Bounded.** A query is interrupted after 30 seconds; at most 5,000 rows come back; the SQL is at most 20,000 characters. Only the tables of the domain the panel is open on can be named.

### Assistant tools

The Ask PRISM assistant (D100) gets three read-only tools; on the query page it also sees the SQL in the editor.

| Tool | Does |
| --- | --- |
| `list_query_tables` | The domain's tables, whether they have data, row counts and columns |
| `query_data` | One SELECT, up to 200 rows back to the model; adds an **Open in query** link |
| `check_requirement` | A requirement in words, one SELECT and an expectation: `no_rows` (the query returns the rows that break the requirement), `some_rows` (an expected case is present) or `row_count` (exactly n rows). Returns the verdict, the count and up to five sample rows |

Each `check_requirement` call is shown in the panel as a check card: the requirement, Passed or Failed, the numbers, the SQL and **Open in query**. The prompt tells the model to report only numbers it queried, and that local data is synthetic. Writes are refused by core, not by the prompt.

API: `GET /api/domains/{domain}/query/tables`, `GET …/query/starter?object=&model=&batch_id=&layer=`, `POST …/query` (`sql`, `limit`, `engine`), and `GET/POST/PUT/DELETE …/saved-queries[/{id}]`. Core: `prism/core/query.py`. UI: `web/src/pages/QueryPage.tsx`.

## 2. Ingestion row filter (plan)

Some files carry rows a domain does not want: other entities, test merchants, journal types that belong elsewhere. Today every row is loaded.

**Spec.** An optional `ingest.filter` on the object spec: a boolean SQL expression over the spec's column names (after renames and typing), for example `journal_type IN ('Settled', 'Refunded') AND merchant_account <> 'TEST'`. A short `ingest.filter_reason` says why, for reviewers. The expression is checked with sqlglot when the spec is saved: only the spec's columns, literals, comparisons, `AND`/`OR`/`NOT`, `IN`, `BETWEEN`, `LIKE`, `IS NULL` and a small list of scalar functions (`upper`, `lower`, `trim`, `coalesce`, `substr`, `cast`); no subqueries, no table names, no aggregates or windows. The same expression runs in DuckDB, Spark SQL (through sqlglot, as model SQL does, D66) and in LUMEN.

**Where it applies.** Between staging and the datalake:
- Staging keeps every row of the file, so file rows still reconcile to staging and the excluded rows can be queried.
- The datalake gets only the rows that match. The run records `rows.filtered_out`, and the reconciliation check becomes staging = datalake + filtered out.
- Full loads close missing keys within the filtered set, which is what "only these rows" means.
- CDC (Qlik, DMS): a key whose new version stops matching is closed in the SCD2 datalake, as a delete would be (`on_unmatch: close`, default); `ignore` keeps the last matching version. A delete is applied whether or not the deleted image matches.
- JDBC: the filter is also pushed into the extract query when it can be transpiled to the source dialect, so fewer rows travel; staging then holds only matching rows and the run says so.

**Editor.** An "Ingestion filter" field on the spec editor's Load step, with **Try on the last file**: core runs `count(*) FILTER (WHERE …)` and a sample of excluded rows over that object's staging table through the query panel's core, and shows "31 of 40 rows would load". Adding, changing or removing a filter is a breaking change (D16): the datalake's contents change, so the editor offers to reprocess loaded files (D44) in the local workspace.

**Publish.** The filter rides in the spec. LUMEN needs a capability `ingest.row_filter` in its release manifest (D90); the Publish gate blocks a spec with a filter on a pinned release that lacks it. A LUMEN addendum would ask for: apply the filter between staging and datalake on Glue and Lambda, count filtered rows into the run record, and the CDC `on_unmatch` rule.

**Size.** About one slice in PRISM (spec field and check, local and Spark engines, run counts, reconciliation, editor field and preview, publish gate) plus the LUMEN work. Recommended as the next slice after this one, once the person confirms that staging should keep every row.

## 3. Requirement to patch (plan)

A new requirement arrives for an existing base or master model, as a Jira story or typed by a person. PRISM analyses it, proposes a patch to the model, runs the patched model on local test data, and validates the result with queries and the assistant. People decide every step.

1. **Ask.** On a model page, **Change from a requirement**: a Jira key (read-only through the Jira MCP the organisation's Bedrock Claude supports, D85) or free text. The Jira key is stored on the spec's `work_items` when the patch is saved.
2. **Analyse.** The model-change agent (Bedrock or Anthropic through Settings, D29/D40) reads the model spec, its inputs' columns and lineage (D101), current tests and examples, and profiles the inputs with `query_data`. It returns:
   - the requirement restated, its assumptions, and questions for the person when the story is unclear,
   - **acceptance checks** written from the requirement, never from the patched SQL's output: each is a SELECT plus an expectation, exactly what `check_requirement` runs, and starts as `to_confirm`,
   - a **model patch**: the complete new model spec, validated, with a diff and its change class, like `propose_spec_change` for objects.
3. **Review.** The person answers the questions, edits or drops checks, and saves the patch as the model's draft. Nothing is saved without that click, and a draft with edits is never overwritten (D100's rule).
4. **Run the draft locally.** **Run draft** builds the draft into `draft.<model>` (its own namespace in the local catalog), leaving `base.<model>` or `master.<model>` as the published version built it. The query panel lists `draft.*` tables, so before and after can be compared in one query.
5. **Validate.**
   - The acceptance checks run against `draft.<model>`.
   - Regression: the model's existing tests and examples (D101 `tests.examples`) run on the draft.
   - A before/after summary per key: rows added, removed, changed, and which columns changed, with an **Open in query** link for each.
   - The assistant explains failures and can propose a revised patch; each round is a new proposal the person accepts or not, at most a few rounds before it hands back.
6. **Accept.** Confirmed acceptance checks become the model's tests (`tests.business` rules or `tests.examples`) so they travel with the spec to LUMEN as data tests. The person publishes the model, and the domain publish opens the pull request; IRIS gates production as for every deployment.

**Depends on.** Model proposals in the assistant (D100 "not in this slice"), draft model tables, D101's examples and lineage, D94's multi-step models for complex masters, and D85's Jira read. **Not before** the base and master build is picked up again.

## Phasing

1. This slice: query panel, saved queries, assistant query and check tools.
2. Ingestion row filter: spec, engines, editor preview, LUMEN capability.
3. Draft model tables (`draft.<model>`) and the before/after summary in the query panel.
4. Requirement to patch: the model-change agent, Jira input, acceptance checks into tests.

## Later

- Query an earlier snapshot (Iceberg time travel) to compare a table before and after a run.
- Query history per person, and sharing a saved query as a link.
- The same `query_data` and `check_requirement` tools on PRISM's MCP server (D100's future), so Claude Code and the organisation's agents can check local test data too.
- A query console against the cloud datalake is not planned: production data stays out of PRISM; IRIS and the domains' own tools own that.
