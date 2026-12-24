# PRISM

_Platform for Reliable Ingestion, Specs and Models._

A declarative, config-driven data platform prototype. One YAML spec per source object drives ingestion, tests and loading from landing to the datalake, and model specs build base and master tables on top (landing → staging → datalake → base → master, on Iceberg); an AI agent drafts specs for a person to approve.

The prototype covers one object end to end: the Adyen Settlement details report (synthetic data) in the `finance_accounting` domain, from landing through staging and datalake to base.

## Start here
- `CLAUDE.md`: rules for Claude Code and for humans
- `docs/plan.md`: scope, architecture, data flow, four-week plan
- `docs/kickoff-prompts.md`: the prompt for each week
- `docs/decisions.md`: decisions and open questions

## Quick start: the Week 1 demo
Needs Python 3.11 to 3.14 (D88). No Java, Docker or database needed for the demo.

macOS or Linux:
```bash
python3 -m venv .venv && . .venv/bin/activate
make setup
make test
make demo
```

Windows (PowerShell, from the repo folder):
```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope Process Bypass
python -m pip install -e ".[dev]"
python -m pytest -q
python -m prism demo
```

`python -m prism demo` resets `landing/` and `warehouse/`, writes four synthetic files, and runs each from landing to base:
1. a clean batch loads and reconciles (file = staging = datalake = base inserted);
2. the same batch re-sent with rows shuffled loads, and the datalake and base skip every row as unchanged;
3. a batch with an extra column stops before staging and records a schema event;
4. a batch with a bad currency and a missing batch number stops at staging with the failing rows listed.

Other commands: `python -m prism validate`, `fmt [--check]`, `schema`, `generate`, `land <file>`, `run [files] [--force]`, `show --layer base --limit 10`, `serve`.

Settings come from `config.yaml` if present, otherwise `config.example.yaml`. Landing column names are set there under `landing_columns`.

## The UI demo
Needs Node.js 20 or newer as well (for building the React app once). From the repo folder, with the virtual environment active:

Windows (PowerShell):
```powershell
python -m pip install -e ".[dev]"     # adds fastapi and uvicorn
cd web; npm ci; npm run build; cd ..
python -m prism serve                 # then open http://127.0.0.1:8000
```

macOS or Linux: `make setup web-setup web-build serve`.

After every pull, build the UI again (`cd web; npm ci; npm run build`, or `make web-setup web-build`): `prism serve` serves the last build, and warns at start when `web/dist` is older than the UI source (D139).

Another app already on port 8000 (D73): start on another port with `python -m prism serve --port 8010`, or set it once with `PRISM_PORT=8010` in `.env` (or `$env:PRISM_PORT = "8010"` in PowerShell) and keep running `python -m prism serve`. The flag wins over the variable; `--host` and `PRISM_HOST` work the same way. For `npm run dev`, set the same `PRISM_PORT` in that terminal so Vite proxies `/api` to it.

Signing in (D47): the app opens on a sign-in page. Pick a demo user (Platform admin, Data engineer, Data steward or Read-only viewer) and use the demo password `prism`, or set your own with `$env:PRISM_DEMO_PASSWORD = "..."` before `python -m prism serve` (the hint then disappears). This is a demo sign-in, not security: the API stays open on 127.0.0.1 unless `auth.enforce_api: true`, and `auth.enabled: false` in config.yaml skips the page. The signed-in name becomes the author of spec drafts. Sign out from the avatar menu.

Domains (D46, D48): the home page lists every domain with its owner, classification, systems and health. "New domain" walks through details, ownership (owner, steward, classification), source systems and a review of the generated domain spec; the domain is saved in the local store (`warehouse/_prism/domains/`), so "Reset local data" removes it, and a repo domain is made permanent with a pull request on `specs/`. From the success screen, "Onboard a source object" runs the usual wizard in the new domain. The Activity log (sidebar) shows sign-ins, new domains, spec drafts and pipeline runs.

Source systems and layers (D56, D57): a source system is the business system (`aps`, `fin`, `bank_gateway`, `adyen`); JDBC, files or CDC is only how it is ingested and shows beside the name. New domain, onboarding and Add database source ask for the system's name and its ingestion method separately, and refuse a name that only names a method (such as `jdbc_extract` or `cdc_feed`). The datalake keeps SCD2 history by standard: a new or changed row becomes a new current version (`record_effective_date`, `record_expiration_date` = `9999-12-31`, `latest_row_indicator` = `Y`) and the version it replaces is closed (`N`), an unchanged row is skipped, a delete closes the current version, and a full extract closes keys that are no longer in it (D58 to D60). Column names and flag values come from `scd2:` in config. Every row carries the run's `etl_business_date`; pick it next to Run now (empty means today). The effective date can come from the arrival time, the business date, a column or the file name (`datalake.effective_date`). The design for run control, audit counts, controls and notifications on the Spark runner is in `docs/run-control-and-controls.md`. Base keeps SCD1 or SCD2 per object. A warehouse built before the systems were renamed is moved to the new names the first time PRISM starts, and an append-only datalake table is converted to SCD2 on its next load.

Navigating the catalog (D41 to D43, D157): the sidebar follows the work. Under the domain switcher (which also holds All domains and New domain) come Overview; Source data, where each source system shows a health dot and object count and opens to list its objects; Build tables (Requests, Models with Base, Master and Mart); Run and check (Run groups, Workflows, Query data); and at the bottom the pages for all domains (Activity log, AI use, App logs, Settings). The domain page lists the source systems and a "Needs attention" list; a source system page has a searchable, filterable objects table (filters stay in the URL, so a view can be bookmarked). Press Ctrl+K (Cmd+K on macOS) anywhere to find a source system, object or column; with nothing typed it lists the objects you opened recently. Besides `adyen`, the domain has three synthetic example systems so the grouping is visible: `aps` (payments database, 2 tables read over JDBC as a full extract every day), `bank_gateway` (8 full-load files) and `fin` (finance platform, 1 Qlik Replicate change feed). Their specs are generated by `python -m data.synthetic.catalog_seed`. CSV file, JDBC and CDC objects run; Kafka and Salesforce objects are specs only for now (D53, D61).

AI spec drafting (optional, D29, D40): install the SDK extra, start PRISM, and set the connection up in Settings > LLM connection (sidebar footer, or the "AI" pill in the top bar). The page saves to `settings.local.yaml` (gitignored); environment variables still win, and the page shows where each value comes from. "Test connection" checks the SDK, the credentials and one small call. Without a working connection, "Draft with AI" falls back to the rule-based draft and the editor says why.

Anthropic API key:
```powershell
python -m pip install -e ".[dev,ai]"
python -m prism serve
# Settings > LLM connection > Anthropic API > paste the key > Save key > Test connection
```
The key is written to `.env` (other lines kept) and only its last four characters are shown afterwards.

Amazon Bedrock with an AWS SSO profile (no Anthropic API key needed):
```powershell
python -m pip install -e ".[dev,ai-bedrock]"   # adds the SDK, boto3 and botocore
aws configure sso                              # once, if you have no profile yet; answer with your organisation's values:
#   SSO session name:        <session name>
#   SSO start URL:           <your SSO start URL>
#   SSO region:              <sso region>
#   then pick the account and role that may use Bedrock, and set
#   default client region:   <bedrock region>
#   profile name:            <profile name>
python -m prism serve
# Settings > LLM connection > Amazon Bedrock > pick the profile > Save > Test connection
```
The page lists the profiles in your AWS config (SSO profiles are marked), shows whether the SSO session is signed in and when it expires, and has "Sign in with SSO", which runs `aws sso login --profile <profile name>` and shows the code to confirm in the browser. If the AWS CLI is not on this machine, the page shows the command to run where it is installed. The region is optional when the profile has one. Bedrock model ids can differ per region and account; if the model is only enabled through bedrock-runtime, pick "InvokeModel" as the Bedrock endpoint and use the inference profile id your account lists. PRISM stores only the profile name; account ids, start URLs and tokens stay in the AWS files.

Config-file set-up still works: `llm` in `config.yaml` and `PRISM_AWS_PROFILE` / `ANTHROPIC_API_KEY` in `.env`, as before.

Assistant (D100, `docs/assistant.md`): "Ask PRISM" in the top bar (Ctrl+I) opens a chat panel on any page. It uses the same LLM connection, knows which page you are on, reads specs, runs, run logs, schema changes, models, run groups, the app log and the docs, and suggests spec changes as a diff that you can save as a draft. It never runs, saves or publishes anything by itself. Without a connection it answers from the docs.

REST API sources (D177, `docs/rest-api-ingestion.md`): "Add source data" has a REST API tile for any API that answers in JSON. Enter the connection, or click "Use the demo API" (no network needed). Paste a curl command or a sample answer, click "Try it" to check the settings with a few small calls, then create the draft. Once published, Run now pulls the changes and loads them.

Salesforce sources (D110, D111, `docs/salesforce-ingestion.md`): on a source system with the Salesforce method, open Connection and objects, type the org's URL and click "Sign in with Salesforce": the org's login page opens in a window, you sign in and allow access, and PRISM keeps the refresh token it gets back. This needs the consumer key of the org's external client app for PRISM in `config.yaml` (`salesforce.oauth.client_id`) and the app's callback URL set to the one the form shows. Client credentials, JWT bearer and the demo org ("Use the demo org", no org needed) are on the same form. PRISM lists the org's objects and imports the ones you pick as drafted specs. The connection is kept as one JSON value, encrypted in PRISM's own store; the key lives in your user settings folder (or `PRISM_SECRET_KEY`), never in the repo or the warehouse. PRISM never writes it to AWS: the deployment puts each environment's secret in Secrets Manager.

Query data (D102, `docs/query-panel.md`): after a local run, "Query data" in the side bar (or on an object, run or model page) runs read-only SQL in DuckDB over that domain's staging, datalake, base and model tables, with a table browser, row limits, a result grid and saved queries per object or model. Only SELECT runs. The assistant can run queries and check the data against a requirement.

VS Code and Cursor extension (D146, `docs/vscode-extension.md`): a plan, not built yet. Data engineers would get the domain tree, spec checks and autocomplete, Run now and Query inside their editor, against the same PRISM server the web app uses. Analysts and stewards keep using the web app.

Guided tour (D200): press Tour in the top bar, or open http://127.0.0.1:8000/#/tour, for a 3-minute walk through the main pages. It only opens pages and changes nothing. A new viewer can follow it alone; the walkthrough below is for a person who shows PRISM.

## Full demo walkthrough (about 20 minutes)
Everything below runs on one machine with synthetic data. Start the app as in "The UI demo" above and open http://127.0.0.1:8000. For a clean start, open any object, ⋯ menu, "Reset local data" (or restart from a fresh checkout).

1. **Sign in.** Pick "Data engineer", type the demo password `prism` and click Sign in. The home page lists every domain with its owner, systems and health.

2. **Two-file demo: onboard a new object.** Click "Add source data" in the sidebar and pick "File based" (the first step asks for the source type), keep the `adyen` system, click "Choose file" and pick `data/demo/payouts_v1.csv`. Review the profile, then click "Draft with AI and open the editor" (or "Rule-based draft" without an LLM connection). Approve, then Publish version 1. Click "Go to the object and run", then Run now: 20 rows load to base.

3. **Two-file demo: a new column arrives.** On the same object, click "Upload file and run" and pick `data/demo/payouts_v2_new_column.csv`. The new column `Bank Country` is flagged and the load stops before staging. Click "Review in spec editor": the column is already added. Approve, Publish version 2, click "Go to the object and run", then Run now. Base has 40 rows and the Data tab shows `bank_country`.

4. **Reprocess a file that is already loaded (D44).** Click "Edit spec", change something (for example the description, or add a business test), Save draft, Approve and Publish version 3. Click "Go to the object and run", then Run now: the file is skipped, and the message says it was loaded with spec version 2 while the live spec is version 3. Click "Reprocess": the file runs again with the new spec and base skips the 20 unchanged rows, so it still has 40.

5. **Rename the object (D45).** ⋯ menu, "Rename object…", type `demo_payouts`, click Rename. Versions, drafts, tables and run history move to the new name. Objects defined in the repo's `specs/` folder are renamed with a pull request instead, and the page says so.

6. **Create a domain (D46).** Open the domain switcher at the top of the sidebar and click "New domain". Details: display name "Treasury and cash management" (the domain name is suggested), a description and tags. Ownership: steward and classification. Source systems: `bank_statements` (CSV files) and, with "Add a source system", `treasury_db` (JDBC). Review the generated domain spec and click "Create domain". On the success screen, click "Onboard a source object" and onboard `payouts_v1.csv` into `bank_statements` as in step 2. The new domain appears on the home page and in the domain switcher.

7. **Import tables from a database (D49).** Switch the domain back to `finance_accounting`, open the `aps` source system, then the "Connection and tables" tab. The form asks for the database type (SQL Server, Oracle, PostgreSQL, MySQL, Teradata or SQLite, with the sign-in each supports, D55); for the demo keep "Sample database" and click "Use the sample database" (a local SQLite file, no server needed): 5 tables in schema `aps` are listed, and 2 (`onetimetransaction`, `paninfo`) are already in PRISM. Tick "Select all new tables" (`chargeback`, `merchantinfo`, `recurringtransaction`) and click "Import, publish and run": each table gets a drafted spec, is published and loads.

8. **Daily full extract into an SCD2 datalake (D58, D60).** Open `paninfo` (Ctrl+K, type `paninfo`) and click Run now: the whole table is extracted to landing and loads 40 rows. Run now again: the extract has the same content, so it is skipped. Back on `aps` > "Connection and tables", click "Simulate source changes" (the next day in the source: 2 rows updated, 2 added, 1 removed in each table). On `paninfo`, set the business date next to Run now to tomorrow and click Run now: the datalake card reads "+2 new · 2 changed · 37 unchanged · 1 removed". On the Data tab (staging and datalake only, D62), the datalake has 44 rows: each changed or removed card has a closed version (`latest_row_indicator` N, `record_expiration_date` = the new business date) and the new versions start on that business date (`effective_date: business_date`); current versions show `9999-12-31`.

9. **Qlik CDC: inserts, updates and deletes (D61).** Open `payment_in_transit` in the `fin` system. Pick "Qlik file 1: Initial" and Run now: 8 payments load. Pick "Qlik file 2: Changes" and Run now: 13 change rows give "+2 new · 6 changed · 5 unchanged · 1 removed" (the 5 "unchanged" are Qlik before-images, which are skipped). On the Data tab > Datalake (16 rows), sort by `payment_id`: payment 3 has three versions (initiated, in_transit, settled), each closed at the next change's `header__timestamp`; payment 4 is closed and has its DELETE row kept as a tombstone; payment 10 was inserted and updated in the same file. With file 2 still picked, ⋯ menu > "Reprocess the selected file": nothing is added, because changes at or below the current `header__change_seq` are skipped.

10. **Other source types (D53).** Click "Add source data" again: besides File based and JDBC, the first step offers CDC (Qlik), CDC (AWS DMS), Kafka, REST API and Salesforce (Bulk API, AppFlow or Pub/Sub API). CDC (Qlik) and CDC (AWS DMS) objects run like `payment_in_transit`. Pick Kafka, choose "New source system…" and name it `payment_events`, name the object `payment_event`, give a topic and the column names, and click "Create draft and open the editor". Approve and publish it: the object is in the catalog with its connection details in the spec, and its page says "Run not available yet". A Salesforce object with AppFlow does run: Run now writes simulated AppFlow output into landing and loads it (D112). JDBC on this step lists the domain's databases ("Import tables") and has the same "Add a database source" form as the domain page: name it `erp_finance_db`, keep "Sample database" and click "Add source" to land on its "Connection and tables" tab.

11. **Models: base from several objects (D50 to D52, D54).** First run Sample 1 on `adyen_settlement_detail` (open it from the `adyen` system, pick Sample 1, Run now). Click "Models" in the sidebar (Base, Master and Mart open under it; D132). A model opens in a five-step wizard: Target, Inputs, Build, Verify, Review and publish.
   - Open `settlement_entry` (Adyen entries joined to the APS one-time transactions on `psp_reference`, built visually). It opens on "Review and publish" with its 13 target columns. Click "Verify": the Adyen input reads its datalake data and an input with no data yet uses a synthetic sample, which the page labels. See the join warning, the tests, and "View output data" or "View SQL". Back on "Review and publish", click "Run locally": `base.settlement_entry` is built (40 rows) and the Runs card shows it.
   - Open `card_transaction` (APS transactions with their card details, built in SQL). Verify, then Run locally (one row per transaction: 20 from the synthetic sample, or the loaded rows if `onetimetransaction` has run).
   - Click "New model", name it `card_by_scheme`, Next, search and add `onetimetransaction` and `paninfo`, Next, click "Suggest joins and columns" (it joins on `pan_id`), Next to Verify, Next to "Review and publish". Save draft, Publish, then Run locally. With an LLM connection, "Ask the agent" on the Build step lets you pick a skill and describe the table instead.

12. **Run it on Spark (D64, optional).** With the Spark set-up done once (`.\scripts\setup-spark.ps1`, no admin rights; see `docs/spark-local-setup.md`), open `payment_in_transit`, pick "Engine: Spark" next to Run now, and run Qlik file 1 and then Qlik file 2: the counts match step 9 ("+2 new · 6 changed · 5 unchanged · 1 removed"), loaded with PySpark and Iceberg `MERGE INTO`. The Runs tab shows "Spark" in the Engine column, and the Data tab > "Spark tables" shows the datalake Spark wrote. In a terminal, `python -m prism runs` prints the run control: business date, run type, attempt, engine, per-layer counts and snapshot ids. Without Java the Engine menu shows Spark greyed out with what is missing, and Local keeps working. The same happens when PySpark in the venv no longer matches the Iceberg jar (for example after another `pip install` changed it): the menu names the `pip install` that fixes it (D88).

13. **Activity log.** Click "Activity log" in the sidebar: sign-ins, the new domain, spec drafts and pipeline runs, newest first.

Shorter paths for practice: the four Adyen samples (open `adyen_settlement_detail`: Sample 1 loads and reconciles, Sample 2 is skipped as duplicates, Sample 3 stops on a new column that you accept in the spec editor and rerun, Sample 4 stops at staging with failing rows on the Tests tab), and `python -m prism demo` from the command line.

Regenerate the two payout files with `python -m data.synthetic.payouts`, the Qlik change files with `python -m data.synthetic.qlik_cdc`, and the sample database with `python -m data.synthetic.sample_db` (this also undoes "Simulate source changes", so step 8 starts from 40 rows again). To try the jdbc connector against a real PostgreSQL or MySQL server, `python -m data.synthetic.sample_db --copy-to PRISM_APS_URL` copies the sample tables to the database whose URL that variable holds (D99).

"Reset local data" (the ⋯ menu on an object page) clears `landing/`, `warehouse/`, drafts, versions, domains and source systems created from the UI, so the demo starts again from version 1. It keeps `settings.local.yaml` and `.env` (including the sample database connection). It stops the Spark session first; a file Windows still holds open is left in place and named in the server log, and everything else is reset (D72).

"Delete object…" (same menu) removes an object onboarded from the UI or imported from a database: its spec and drafts, its tables on both the local and the Spark engine, its loaded-file records, runs and run-control load state. An object defined in `specs/` is removed from this workspace only; the repo file stays and "Reset local data" brings it back (D76). Do not delete spec files or `warehouse/` folders by hand while the app runs; if you did, the pages skip what they cannot read (a warning names it in the server window) and the next Spark run starts its staging read again (D72).

Onboarding ends at the datalake (D71, D74): "Also keep a 1:1 base table" in the spec editor is unticked unless the spec says `base.enabled: true`, and the base settings appear only when it is ticked. Tick it only when you want a base table that mirrors the datalake one to one; base and master tables are otherwise built on the Models page. The seeded objects in `specs/` keep their base table.

"Edit domain" on a domain page changes its owner, description, steward, classification and tags; "Add source system" adds a system of any type (File based, CDC, Kafka, Salesforce, or JDBC with its connection). Name the business system, not the method. File onboarding can also create a new file system on the spot. A repo domain's edits stay in this workspace until "Reset local data" (D77).

"Rename system" on a source system page (D75) renames a system added from the UI and moves its objects, specs, local tables, landing folders and run history; Spark tables are rebuilt on the next Spark run. A system defined in `specs/` is renamed in this workspace only, until "Reset local data" (D76). "Delete system" (same page) deletes the system and every object in it; a seeded system is hidden in this workspace until Reset. A system or object that a model reads cannot be deleted until the model stops using it. "Delete object" is in the object page ⋯ menu and in the spec editor. Business tests in the spec editor can be added, renamed and removed freely ("Add business test").

Large database tables (D69): importing a table reads only a profile sample (`jdbc.profile_rows`, 1,000 rows, limited in the database query), and a run streams the table to landing in parts of `jdbc.chunk_rows` rows (100,000 by default; `PRISM_JDBC_CHUNK_ROWS` overrides it, 0 turns it off). Each part loads as its own run, one after another, so memory stays flat; a full snapshot closes keys missing from all of its parts once, at the end. For tables of millions of rows, run on the Spark engine.

For UI development, run `python -m prism serve` in one terminal and `cd web; npm run dev` in another, then open http://localhost:5173 (Vite proxies `/api` to port 8000, or to `PRISM_PORT`). UI tests: `cd web; npm test`.

## Full setup (from week 2)
```bash
cp .env.example .env
cp config.example.yaml config.yaml   # fill in locally; both files are gitignored
make db-up                           # Postgres in Docker
make test
```

## Before calling a change done: make verify
`make verify` runs every check and prints one summary to paste into the pull request (D105): Python tests, web dependencies (installed with `npm ci` when missing or stale), the UI build and tests, line endings and the scrub check. Each check ends PASS, FAIL or NOT OBSERVED; a check that did not run is never counted as a pass.

```bash
make verify                 # macOS or Linux, virtual environment active
```
```powershell
python scripts/verify.py    # Windows, no make needed
```

Exit code 0 is `RESULT: PASS`, 1 is `FAIL`, 2 is `INCOMPLETE` (a required check did not run, e.g. with `--skip-web`). It needs Python with `pip install -e ".[dev]"` and Node.js 20 or newer.

How changes are planned, built and checked (intent, spec, plan, test record, reviewer and verifier agents) is in `design/README.md`; the standards are in `.claude/skills/` and the map of the code in `analysis/repo-map.md`.

## Layout
```text
prism/core/             spec models, compiler, metadata repo, test generator
prism/connectors/       file_csv, jdbc
prism/engine/           engines: local Iceberg (PyIceberg) now, Spark Declarative Pipelines next
prism/api/              FastAPI (thin); serves the built UI too
prism/mcp/              MCP server (thin)
prism/agents/onboard/   onboard agent and skill loader
web/                    React app
specs/                  one YAML per object; specs/<domain>/models/ holds base and master model specs
skills/                 playbooks the agent loads by rule
.claude/skills/         development standards, one skill each; .claude/agents/ reviewer and verifier
analysis/               repo map, refreshed before each cycle
design/                 change folders (intent, spec, plan, test record) and their templates
scripts/                verify.py (make verify), scrub_check.py (make scrub), Spark setup for Windows
db/migrations/          Alembic
data/synthetic/         generator and fixtures
tests/                  pytest
```

## Before copying this code anywhere
Run `make scrub` (Windows: `python scripts/scrub_check.py --strict`). It needs a `.scrub-patterns` file (gitignored) listing your personal details, one per line. See "Moving to another organisation's repo" in `docs/plan.md`.
