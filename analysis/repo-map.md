# PRISM repo map

Checked against `feature/prism-demo` at `e3b290c` (2026-12-09); model stages added 2026-12-17 (D156); side menu 2026-12-17 (D157); sticky action bar 2026-12-18 (D159); JSON files 2026-12-22 (D178); standard columns 2026-12-22 (D182); table register 2026-12-22 (D183); change list 2026-12-22 (D187); changed rows 2026-12-23 (D192, D196); table format 2026-12-23 (D198); end of day check 2026-12-24 (D204); lineage 2026-12-23 (D193); glossary 2026-12-23 (D195); guided tour 2026-12-23 (D200); live marts 2026-12-24 (D211); history in models 2026-12-24 (D214); code lists 2026-12-25 (D218); history in AWS 2026-12-25 (D219); visual mapping 2026-12-26 (D221, D223 to D228). Refresh with the comprehend skill before each cycle.

PRISM is a pipeline studio: people onboard source objects and design models from a React UI; one YAML spec per
object drives landing -> staging -> datalake (SCD2), model specs build base and master, and PRISM publishes specs
to domain repositories as pull requests. It runs locally on PyIceberg (default), Spark or DuckDB (models). LUMEN
runs the jobs in AWS and IRIS gates releases; both are separate repositories.

## Layout
| Path | What is there |
|---|---|
| `prism/core/` | All logic: specs, lifecycle, catalog, pipeline, models, publish, assistant, settings |
| `prism/engine/` | Engines behind one interface: local PyIceberg, Spark |
| `prism/connectors/` | `file_csv` (land, read, hash, schema change), `file_json` (split a large JSON file, D178), `jdbc` (drivers, vendors, extract) and `salesforce` (OAuth sign-in, REST metadata, REST and Bulk API 2.0 queries, demo org) |
| `prism/api/app.py` | FastAPI routes (thin, ~1,100 lines); serves `web/dist` |
| `prism/cli.py` | `python -m prism ...`: validate, fmt, schema, generate, land, run, json-split, json-sample, show, demo, engines, runs, lineage, glossary, serve |
| `prism/mcp/`, `prism/agents/onboard/` | Placeholders for the MCP server and agent; empty today |
| `web/src/` | React app: `pages/` (one file per screen), `editor/` (spec editor), `assistant/`, `components/`, `tour/` (the guided tour, D200), `api.ts` |
| `specs/finance_accounting/` | `_domain.yaml`, objects per system (`adyen`, `aps`, `bank_gateway`, `customer_mdm`, `fin`, `treasury`), `models/` |
| `data/synthetic/` | Generators: `catalog_seed` (seeded specs), `generate` (Adyen), `qlik_cdc`, `dms_cdc`, `mdm_json` (customer export of any size), `sample_db`, `payouts` |
| `skills/` | Runtime skills the AI drafter and assistant read (Adyen report, file CSV, platform standards, business glossary, data governance, data classification) |
| `prism/core/model_skills/` | Modelling agent skills (latest record, conform and join, reconcile, golden record) |
| `.claude/skills/`, `.claude/agents/` | Development standards, reviewer and verifier (D105) |
| `design/`, `analysis/` | Change folders and templates; this map |
| `docs/` | Plan, decisions, design pages per topic |
| `scripts/` | `verify.py` (make verify), `scrub_check.py` (make scrub), Spark setup for Windows |
| `tools/hadoop/bin/` | winutils.exe and hadoop.dll for Spark on Windows (D68) |
| `tests/` | pytest, one file per area; Spark tests marked `spark` and skipped without Java |

Local state, all gitignored: `landing/`, `warehouse/` (Iceberg tables, SQLite catalog, `_prism/` local stores),
`logs/`, `config.yaml`, `.env`, `settings.local.yaml`.

## Main flows
1. **Onboard an object** (D28, D29, D53, D71). `OnboardWizard.tsx` -> source type first (`source_types`) ->
   sample upload and profile (`onboard`) -> rule draft, optionally improved by AI (`ai_draft`, `llm`) -> draft in
   the local store (`lifecycle`) -> spec editor (`SpecEditor.tsx`) -> approve and publish (`catalog`,
   `lifecycle`). Ends at the datalake; `base.enabled` is false for new objects. The draft buttons and the
   editor's Save, Approve and Publish sit in `ActionBar`, stuck to the bottom of the window (D159).
2. **Run a file** (D19, D21, D56, D58). Run now -> `catalog.run_object` -> `file_csv.connector.land_file` ->
   `pipeline.run_file`: header compare (schema event and stop), `staging` types rows and computes the null-safe
   key, `checks` and `rules` run, the engine merges the datalake as SCD2, optional base, reconciliation ->
   `ledger`, `run_control`, `run_log`, `activity`.
3. **Database source** (D49, D55, D69). `DatabaseSource.tsx` -> `jdbc_source` lists and imports tables as drafts
   -> `connectors/jdbc/extract` streams a table to landing CSV parts -> flow 2. Connection URLs come from env vars
   (`local_systems`), never specs. Salesforce (D110) mirrors it: `SalesforceSource.tsx` -> `salesforce_source`
   signs in through `connectors/salesforce` (Sign in with Salesforce: web server flow with PKCE, callback
   `/api/salesforce/oauth/callback`, D111; connection JSON encrypted by `secret_store`, the same JSON in Secrets
   Manager, put there by the deployment), lists objects and drafts specs from each describe. Run now on Bulk API and
   REST API objects pulls records from the org (`salesforce_pull`, D120: SOQL window, landing CSV parts, flow 2);
   on Pub/Sub API objects it listens to the change event channel for a few minutes (`salesforce_pubsub`, D121). AppFlow objects (D112) run locally on simulated flow output (`appflow`) and publish a
   generated flow plus the split load.
   REST API objects (D176, D177): `RestApiOnboarding.tsx` and `RestApiSource.tsx` -> `rest_source` (connection, sample,
   Try it checks, draft; `rest_curl` reads a pasted curl command) -> `connectors/rest_api`. Run now -> `rest_pull`
   (window, raw pages and part files in landing, deletes, watermark) -> flow 2, or `rest_tables` when lists have their
   own tables (D179: `json_source.TableLoad`, one run for the window).
4. **CDC files** (D61, D97, D98). Qlik and AWS DMS change files are file objects with an op column and a CDC tool
   on the system method (`system_methods`, `catalog.cdc_tool`); flow 2 applies inserts, updates and deletes.
   **JSON files** (D178). `JsonOnboarding.tsx` -> `json_onboard` (profile and rule draft) -> editor (`ChildTables.tsx`).
   Run now -> `catalog.run_object` -> `json_source.run`: `file_json/splitter` streams the file and writes only new and
   changed records to parts, `file_json/flatten` opens each part into rows for the object and its child tables
   (`spec.child_spec(name)`), and `pipeline.run_file` loads each table; child rows a record no longer has are closed.
5. **Models** (D50 to D54, D94, D115). `ModelsPage.tsx`, `ModelDesigner.tsx` (Steps tab: `ModelSteps.tsx`) ->
   `model_spec`, `modelling` (preview and run on DuckDB, or Spark; declared load with record hash and audit
   before publish), `model_steps` (compiles typed steps to one WITH query, binds `:name` parameters, cuts stages at kept steps, D156),
   `model_agent` with `model_skills/`; `sample_data` seeds rows when an input has none. Import existing job:
   `ImportJobPage.tsx` (`ImportSources.tsx`) -> `import_sources` reads the script from an AWS Glue job or a
   linked domain repository (D118), `legacy_import` drafts a multi-step model from a PySpark or SQL script.
   Workflows (D117): `Workflows.tsx` -> `workflow_spec`, `workflows` (graph analysis, derived dependencies, local
   run node by node, run records) and `conditions` (the `when` language, parsed, never `eval`'d).
   Requests (D134): `RequestsPage.tsx`, `RequestPage.tsx` -> `change_requests` (request store, stages, file
   versions with author, accept and self-accept, flags) and `request_agent` (analyst turns that fill
   `request_templates/` intent and spec, with a rule-based fallback; flags by rules); after the spec,
   `request_delivery` drafts plan.md checks, builds through `model_agent`, verifies on the local engine and
   reviews (D136); Live publishes the model and opens the domain repo PR with the request's files. Jira and
   Confluence sources through `work_items` (mock until an MCP client is built). A failed Verify line offers
   Fix with agent: `request_fixes` plans the options in plain words, `change_requests.apply_fix` does the one
   a person picks (D143).
   Before the spec, plan and build turns a request takes a person's intent edit (title, model name) and looks at
   the catalog again (D160). Names in flags and files are chips (`components/CatalogNames.tsx`) that open
   `object_card` (columns, loads by engine, masked sample rows, closest names).
6. **Publish to domain repo** (D86, D87, D90, D96, D113). Object page -> `domain_publish.preview` and
   `open_pull_request` -> `job_bundle` renders spec, job config pinned to LUMEN (`lumen_pins`), how a Lambda
   staging job starts (`job_start`: orchestrator by default, or file arrival with SNS alerts), CloudFormation,
   CodePipeline files and the PR check (`domain_repo_files/prism_check.py`); a JSON object also gets a `json` section
   and is held back until its LUMEN release can run it (D180) -> `github_client` writes a branch and
   PR. Repo links live on the domain (`repo_link`, `domain_repos`). PRISM never deploys; IRIS gates releases.
7. **Run groups** (D80, D91, D92). `RunGroupEditor.tsx` -> `run_group_spec`, `run_groups.run_group` runs members
   locally; publish writes one group job config.
8. **Assistant and query** (D100, D102). `AssistantPanel.tsx` -> `assistant` (read-only tools, proposals become
   drafts on click); `QueryPage.tsx` -> `query` (one SELECT in DuckDB over copied tables).
9. **Domains, systems, navigation** (D42, D46, D57, D76, D104). `domains`, `domain_store`, `local_systems`,
   `system_methods`, `local_overrides` (workspace-only changes to seeded content), `navigation` (sidebar with each
   system's objects, search). The side menu is `Sidebar` in `web/src/components/layout/AppShell.tsx` (D157).
10. **Settings and sign-in** (D40, D47, D89, D182). `settings_store` (LLM connection, names of the standard columns,
    writes `settings.local.yaml` and `.env`), `aws_profiles` (reads AWS SSO profiles), `auth` (demo sign-in only), `app_log` (masked log + page).

## Modules
Core (`prism/core/`):
- Specs: `spec` (Pydantic object and domain specs, method-word check), `spec_io` (YAML load, canonical writer),
  `types` (parse and Arrow types), `config` (settings, landing and SCD2 names from config), `standard_columns` (every
  column PRISM adds, its place in each layer, changed names and tables with earlier names, D182).
- Lifecycle and catalog: `lifecycle` (draft, approve, publish), `catalog` (the facade front ends call: domains,
  objects, runs, drafts, rename, delete, reset), `navigation`, `activity`.
- Domains and systems: `domains`, `domain_store`, `local_systems`, `system_methods`, `system_renames` (one-time
  local migration, D57), `local_overrides`.
- Onboarding: `onboard`, `source_types`, `ai_draft`, `llm`, `jdbc_source`, `salesforce_source`.
- JSON files (D178): `json_path` (paths such as `$.a.b`), `json_source` (split, load part by part, carry on after a stop),
  `json_first_load` (into empty tables: parts prepared at the same time, one save per table), `json_onboard` (profile a sample, find lists and kinds, rule-based draft).
- Salesforce AppFlow (D112): `appflow` (flow names and landing layout, job config section, the flows in
  CloudFormation on top of the split load, simulated AppFlow output for Run now, the keys snapshot guard).
- Salesforce pulls (D120): `salesforce_pull` (Run now on Bulk API and REST API objects: SystemModstamp window and
  watermark, landing parts, deletes through queryAll or the keys guard); `salesforce_pubsub` (D121: short listen,
  changed records read again by Id, deletes closed, replay id).
- REST API (D177): `rest_source` (connection, first answer to settings, checks with fingerprints, rule-based draft,
  open items before Approve), `rest_curl` (curl text to request, secrets taken out), `rest_pull` (Run now: windows,
  slices, recheck, date range again, deletes, new-field events), `rest_tables` (one window into the object's table and
  its child tables, D179).
- Shared by pulls: `watermarks` (last loaded window per object), `json_path` (`$.a.b` paths, numbers kept as text;
  also used for JSON files).
- Running: `pipeline`, `staging`, `checks`, `rules`, `ledger`, `run_control`, `run_log`, `run_groups`,
  `run_group_spec`.
- Models: `model_spec`, `modelling`, `model_steps` (multi-step models: step compiler and parameters, D115),
  `legacy_import` (Import existing job: script to draft multi-step model, D116), `import_sources` (script from a Glue job or a linked repo, D118), `model_agent`, `sample_data`.
- Hashes on model tables: `row_hash` (key and record hash; the Spark engine makes the same text in Spark SQL, D191).
- Change list (D187): `change_list` (table, columns, what counts as a change, recent changes by load). Both engines write
  it before the datalake save (`_list_changes`, `_listed`). Web: `ChangeList.tsx`.
- Models that build only the changed rows (D192): `sql_reach` (which keys a change in an input reaches, from the SQL),
  `changed_rows` (the plan, when all rows are built, the saved place; no engine code), `changed_check` (random changes, both
  ways compared). `modelling` has the two `Ops` (DuckDB, Spark). Web: `ChangedRows.tsx`. Such a model keeps its own
  change list, written by both engines in `_list_model_changes` (D196). Risky: a wrong `touches` leaves old
  rows and gives no error, so change these only with `tests/test_sql_reach.py` and `tests/test_rebuild_changed.py`.
- Iceberg table format 2 or 3 (D198): `table_format` (texts, who reads a table in Athena, the format each table has now).
  The Spark engine moves a table up in `_in_format`; nothing moves one down. Web: `TableFormat.tsx`.
- Table register (D183): `freshness` (times such as "30 minutes", the standard of each latency, `speed` in code, D206), `register` (every published
  table with owner, speed, refresh, users and flags; CSV and JSON export). Web: `RegisterPage.tsx`, `SpeedFields.tsx`.
- End of day check (D204): `day_check` (source numbers against datalake numbers, five words, CSV and JSON export). The
  source side of a database is `Connection.numbers` and `keys` in `prism/connectors/jdbc/extract.py`. Results are in the
  run control database. It must stay read only (`tests/test_day_check.py`). Web: `DayCheckPage.tsx`, `DayCheck.tsx`.
  Models (D209): `day_check_models` (a line over an input against a line over the table, the word Behind, and the proposal
  from the formulas of `sql_lineage`). Tests: `tests/test_day_check_models.py`. Web: `ModelDayCheck.tsx`.
  AWS (D210): `day_check_job` writes the SQL of both sides into the job configs. Tests: `tests/test_day_check_job.py`.
- Rows that wait in staging (D212): `waiting` (which loads can wait, the SQL that puts waiting rows over the datalake, reading both at
  one moment), `pipeline.load_waiting`, table `staging_waiting` in run control. Risky: the second half of a load, `pipeline._to_datalake`,
  runs for a new file and for a waiting batch.
- Live marts in AWS (D213): `live_job` (the SQL for waiting rows in the job config, what publish says), `job_start.datalake_every` (the
  clock of the datalake step). Tests: `tests/test_live_job.py`.
- Live marts (D211): `live_model` (the SQL of the followed models inside the SQL of the mart, runs after a load, the draft of
  Make a live mart). `modelling` builds from `live_model.expanded`; the spec on disk stays short. Web: `LiveMart.tsx`. Risky: a
  model whose table is not equal to the rows of its SQL must be refused in `_why_not`. Tests: `tests/test_live_mart.py`.
- History in base and master models (D214): `model_history` (what a version is, the names, the check, the rows of the local engine),
  `prism/engine/spark_versions.py` (the same rows with a MERGE). A table with versions has the property `prism.versions`, and both engines
  give only the latest rows unless `versions=True` is asked. Web: `KeepHistory.tsx`. Risky: a new reader that opens an Iceberg table
  itself counts old versions too. Read through the engine, or use `model_history.latest`. Tests: `tests/test_model_history.py`.
- Surrogate keys and links (D216): `surrogate_keys` (the number, the SQL around the SQL of a model, the checks of a run).
  `modelling.with_keys` gives the model as it runs, and `live_model.expand` calls it. The version numbers are written by
  `model_history.Local` and `spark_versions.Write`. Web: `KeysAndLinks.tsx`. Risky: the number must stay the same on each engine
  and in each release, or links find nothing. Tests: `tests/test_model_links.py`.
- Fill the past (D217): `fill_history` (the plan, the days, the builds in the background), `past_join` (the end: the filled versions
  and what only the table knows, as one SQL for both engines). An engine with `as_of` gives the
  datalake rows of that time, and the build code stays the same. The rows go to `<model>__fill`, which takes the place of the
  table at the end. Web: `FillHistory.tsx`. Risky: a new way to read an input must know `as_of`. Tests: `tests/test_fill_history.py`.
- Code lists (D218): `code_lists` (the spec, its files and page, the Excel file, the join, the warning), called by
  `surrogate_keys.with_keys`. `xlsx.read_first_sheet` reads the file. Web: `CodeListsPage.tsx`, `CodeColumns.tsx`. Risky: a place
  that reads `spec.build` without `modelling.with_keys` does not see these columns. Tests: `tests/test_code_lists.py`.
- History, keys and code lists in AWS (D219): `history_job` (the blocks of the job config, the notes, and the jobs of the domain that
  read the table), called by `modelling.spark_compiled` and by the publish of a model. Tests: `tests/test_history_job.py`.
- Lineage (D193): `sql_lineage` (follows the columns of one query to its inputs), `lineage` (the graph of a domain from
  the published specs: map, table, column, impact of a spec change, CSV and JSON export). Worked out on request, not
  stored. Web: `LineagePage.tsx`, `LineageMap.tsx`, `ImpactList.tsx` (in the spec editor).
- Visual mapping (D50, D221, D223): `model_spec.Mapping` (primary input, joins, filters, target columns, a column
  can be a total), `compile_mapping` (one plain SELECT, grouped when a column is a total), `mapping_problem` (plain
  words where the engine would give its own error). Web: `VisualBuilder` in `ModelDesigner.tsx`, and the edits of the
  draft in `modelEdit.ts` (`compileMapping` gives the same text as core), and `FormulaBox.tsx` (the large box of a worked-out
  column, D227).
- Visual tab of a SQL model (D197): `sql_view` (reads a query into parts, makes and checks one edit),
  `sql_text` (where each piece is in the text, and changes made right there; a wrong place would change other SQL, so change
  it only with `tests/test_sql_view.py`),
  `modelling.sql_parts`, and the kept earlier build (`earlier.yaml`). Web: `SqlVisual.tsx`, `SqlFlow.tsx` (the diagram).
- A new short name of an input (D228): `input_rename` puts it into the SQL or the steps of a model, at its places in
  the text. The page changes a visual mapping itself (`renameInput` in `modelEdit.ts`).
- Flow picture (D197, D226): `SqlFlow.tsx` lays out the boxes from their text, moves them, and draws a join line. A
  SQL model gets its boxes from `flowNodes`, a visual mapping from `mappingNodes` and `joinByLine` in `modelEdit.ts`.
- Glossary (D195): `glossary` (rules of each column, inherited through `lineage`, and the terms; one JSON file for each
  domain), `term_names` (naming rules), `glossary_agent` (drafts, no table values), `glossary_sheet` and `xlsx` (the Excel
  sheet). Web: `GlossaryPage.tsx`, `TermForm.tsx`. The rules people follow are in `skills/business-glossary`.
- Workflows (D117): `workflow_spec`, `workflows`, `conditions`.
- Requests (D134, D136, D143): `change_requests`, `request_agent` (with `request_templates/`), `request_delivery`, `request_fixes` (Fix with agent on failed Verify lines), `work_items`, `object_card` (check a name in a request, D160).
- Publish: `domain_publish`, `job_bundle`, `github_client`, `domain_repos`, `repo_link`, `lumen_pins`, `lumen_releases` (which LUMEN releases exist, D186),
  `job_start`, `domain_repo_files/prism_check.py` (copied into domain repos).
- Assistant and data: `assistant`, `query`.
- Wording (D142): `plain_language` (hard-word list, writing rules added to every LLM call, the checker behind
  `scripts/plain_language.py`).
- AI use (D145): `ai_log` (AI action log: tokens, cache, cost, latency, what became of each answer, per request),
  `grounding` (names in agent SQL, worked examples and checks against the real schema), `context_budget`
  (compact inputs, trimmed rows, catalog in focus). `llm` marks the fixed prompt for the provider's cache.
- AI evals (D166): `evals` (golden set in `evals/golden/`, rule-based scores, stand-in AI through `llm.stubbed`,
  runs recorded in `ai-evals.jsonl` beside the AI use log; `make eval`, `make eval-live`, a step of `make verify`).
  Web: `AiEvals.tsx` (AI test runs on the AI use page).
- AI review (D153): `ai_review` (confidence level and reasons for AI drafts, assistant proposals and Fix with
  agent options; the check list a person ticks before accepting, enforced by the callers). Web: `AiReview.tsx`.
- Old checks (D201, D202): `grounding.missing_columns` finds them, `check_rewrite` lets the agent rewrite them and judges each
  answer. Web: `OutOfDateChecks.tsx`, and the Undo helpers in `modelEdit.ts`.
- Sensitive data (D154): `sensitive_data` (labels from the scheme in config, masks or hides values before any AI
  call; `llm` runs its last line on every call and the AI action log records what it masked, never a value).
- Access (D169): `access` (roles, what each may do on a request, the mock directory, the groups proposed to IS,
  the people source), `people` (who can be named on a request stage).
- Asked changes (D208): `asked_changes` (the changes sent to a build, one point each, the agent's answer on each point, and
  the reading of builds saved before that).
- Asset locks (D171): `asset_locks` (who may change an ingestion object, model, run group or workflow; every save,
  publish, discard, rename and delete calls `guard`; requests take and release their model's lock: the public
  request actions in `change_requests` are wrapped at the end of the module to run in the request's scope). Web:
  `AssetLock.tsx` on each asset page.
- Platform: `settings_store`, `aws_profiles`, `auth`, `app_log`, `secret_store` (connection secrets encrypted at
  rest, key outside the repo, D111), `web_bundle` (serve warns when web/dist is older than web/src, D139).

Engines (`prism/engine/`): `base` (interface), `local_iceberg` (PyIceberg + SQLite catalog, default),
`spark_iceberg` (PySpark 4.1 MERGE INTO, run control tables, model stages with cache/persist/work tables, models written with a MERGE).

Connectors (`prism/connectors/`): `file_csv/connector`; `file_json/reader` (one record at a time, every layout),
`file_json/index` (record hashes in SQLite), `file_json/splitter` (parts and checkpoints), `file_json/flatten` (records to
rows); `jdbc/drivers`, `jdbc/vendors` (SQL Server, Oracle,
PostgreSQL, MySQL, Teradata, SQLite), `jdbc/extract`; `salesforce/auth` (OAuth flows, connection JSON),
`salesforce/client` (REST session with token refresh, REST query pages, Bulk API 2.0 query jobs),
`salesforce/mock_org` (demo org for the UI and tests, with records, paging, Bulk jobs and change events),
`salesforce/pubsub` (Pub/Sub API gRPC subscriber, optional extra `salesforce-pubsub`); `http` (one HTTPS call with the
standard library, shared by Salesforce and REST APIs, redirects left to the caller); `rest_api/connection` (sign-in flows,
connection JSON), `rest_api/client` (calls with rate limit and token renewal), `rest_api/pages` (paging styles),
`rest_api/reader` (raw pages to typed records), `rest_api/mock_api` (demo API for the UI and tests).

## Risky areas
- **`catalog.py` (~1,000 lines) and `api/app.py` (~1,100 lines).** Every front end goes through them. Keep routes
  thin; new behaviour goes in a focused core module with its own tests.
- **`engine/spark_iceberg.py` (~2,000 lines).** Its tests are skipped without PySpark and Java, so in the cloud and
  on most laptops they are NOT OBSERVED. SCD2 changes must land in both engines and be run on Spark once.
- **SCD2 and reconciliation** (`local_iceberg`, `spark_iceberg`, `pipeline`). Silent data errors: duplicate
  current rows, unclosed keys on full extracts, reprocessing that adds versions.
- **Writes outside the warehouse.** `github_client`/`domain_publish` write to real repositories with a token;
  `settings_store` writes keys into `.env`; `secret_store` makes a key file in the user's settings folder (tests
  point `PRISM_SECRET_KEY_FILE` at `tmp_path` in `conftest.py`; a lost key means signing in again); `local_overrides`, `system_renames` and rename/delete in `catalog`
  move local data. Test with `tmp_path` and fakes only.
- **Asset locks (D171).** A new function that changes an asset must call `asset_locks.guard`, and a new public
  request action must be added to the wrapped list at the end of `change_requests`, or it skips the lock.
- **Safety guards.** `query` (must stay one read-only SELECT), `rules` (expression language, no eval), `app_log`
  (secret masking), `auth` (demo only, not a security boundary).
- **Contracts with other repos.** `job_bundle` output, `prism_check.py` and the LUMEN capability manifest are read
  by domain repos and LUMEN; a change there needs a decision and a LUMEN note.
- **Standards drift.** `skills/platform-standards/SKILL.md` still names `effective_from`, `effective_to`,
  `is_current` (replaced by D58), and CLAUDE.md's engine line still names Spark Declarative Pipelines while D63
  and D64 chose PRISM's own MERGE runner. Both feed people or the AI drafter; fix in their own slice.
- **Windows.** Development laptops run Windows, some without admin rights and on Python 3.14 (D67, D88). Shell scripts and
  `make` may be missing there; use `python scripts/verify.py`. Line endings are LF by `.gitattributes`, except
  `.ps1` and `.bat`.
