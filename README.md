# PRISM

_Platform for Reliable Ingestion, Specs and Models._

A declarative, config-driven data platform prototype. One YAML spec per source object drives ingestion, tests and loading from landing to base; an AI agent drafts specs for a person to approve.

The prototype covers one object end to end: the Adyen Settlement details report (synthetic data) in the `finance_accounting` domain, from landing through staging and datalake to base.

## Start here
- `CLAUDE.md`: rules for Claude Code and for humans
- `docs/plan.md`: scope, architecture, data flow, four-week plan
- `docs/kickoff-prompts.md`: the prompt for each week
- `docs/decisions.md`: decisions and open questions

## Quick start: the Week 1 demo
Needs Python 3.11 or newer. No Java, Docker or database needed for the demo.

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

Signing in (D47): the app opens on a sign-in page. Pick a demo user (Platform admin, Data engineer, Data steward or Read-only viewer) and use the demo password `prism`, or set your own with `$env:PRISM_DEMO_PASSWORD = "..."` before `python -m prism serve` (the hint then disappears). This is a demo sign-in, not security: the API stays open on 127.0.0.1 unless `auth.enforce_api: true`, and `auth.enabled: false` in config.yaml skips the page. The signed-in name becomes the author of spec drafts. Sign out from the avatar menu.

Domains (D46, D48): the home page lists every domain with its owner, classification, systems and health. "New domain" walks through details, ownership (owner, steward, classification), source systems and a review of the generated domain spec; the domain is saved in the local store (`warehouse/_prism/domains/`), so "Reset local data" removes it, and a repo domain is made permanent with a pull request on `specs/`. From the success screen, "Onboard a source object" runs the usual wizard in the new domain. The Activity log (sidebar) shows sign-ins, new domains, spec drafts and pipeline runs.

Source systems and layers (D56, D57): a source system is the business system (`erp_core`, `bank_gateway`, `finance_ledger`, `adyen`); JDBC, files or CDC is only how it is ingested and shows beside the name. New domain, onboarding and Add database source ask for the system's name and its ingestion method separately, and refuse a name that only names a method (such as `jdbc_extract` or `cdc_feed`). The datalake keeps SCD2 history by standard: a new or changed row becomes a new current version (`effective_from`, `effective_to`, `is_current`) and the version it replaces is closed, an unchanged row is skipped, and a delete closes the current version. Base keeps SCD1 or SCD2 per object. A warehouse built before the systems were renamed is moved to the new names the first time PRISM starts, and an append-only datalake table is converted to SCD2 on its next load.

Navigating the catalog (D41 to D43): the sidebar has a domain switcher, the domain's source systems with a health dot and object count each, and your recent objects. The domain page lists the source systems and a "Needs attention" list; a source system page has a searchable, filterable objects table (filters stay in the URL, so a view can be bookmarked). Press Ctrl+K (Cmd+K on macOS) anywhere to find a source system, object or column. Besides `adyen`, the domain has three synthetic example systems so the grouping is visible: `erp_core` (25 tables read over JDBC), `bank_gateway` (8 full-load files) and `finance_ledger` (1 change feed). Their specs are generated by `python -m data.synthetic.catalog_seed`. CSV file and JDBC objects run; CDC, Kafka and Salesforce objects are specs only for now (D53).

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

## Full demo walkthrough (about 20 minutes)
Everything below runs on one machine with synthetic data. Start the app as in "The UI demo" above and open http://127.0.0.1:8000. For a clean start, open any object, ⋯ menu, "Reset local data" (or restart from a fresh checkout).

1. **Sign in.** Pick "Data engineer", type the demo password `prism` and click Sign in. The home page lists every domain with its owner, systems and health.

2. **Two-file demo: onboard a new object.** Click "Onboard a source" in the sidebar and pick "File based" (the first step asks for the source type), keep the `adyen` system, click "Choose file" and pick `data/demo/payouts_v1.csv`. Review the profile, then click "Draft with AI and open the editor" (or "Rule-based draft" without an LLM connection). Approve, then Publish version 1. Click "Go to the object and run", then Run now: 20 rows load to base.

3. **Two-file demo: a new column arrives.** On the same object, click "Upload file and run" and pick `data/demo/payouts_v2_new_column.csv`. The new column `Bank Country` is flagged and the load stops before staging. Click "Review in spec editor": the column is already added. Approve, Publish version 2, click "Go to the object and run", then Run now. Base has 40 rows and the Data tab shows `bank_country`.

4. **Reprocess a file that is already loaded (D44).** Click "Edit spec", change something (for example the description, or add a business test), Save draft, Approve and Publish version 3. Click "Go to the object and run", then Run now: the file is skipped, and the message says it was loaded with spec version 2 while the live spec is version 3. Click "Reprocess": the file runs again with the new spec and base skips the 20 unchanged rows, so it still has 40.

5. **Rename the object (D45).** ⋯ menu, "Rename object…", type `demo_payouts`, click Rename. Versions, drafts, tables and run history move to the new name. Objects defined in the repo's `specs/` folder are renamed with a pull request instead, and the page says so.

6. **Create a domain (D46).** Click "New domain" in the sidebar. Details: display name "Treasury and cash management" (the domain name is suggested), a description and tags. Ownership: steward and classification. Source systems: `bank_statements` (CSV files) and, with "Add a source system", `treasury_db` (JDBC). Review the generated domain spec and click "Create domain". On the success screen, click "Onboard a source object" and onboard `payouts_v1.csv` into `bank_statements` as in step 2. The new domain appears on the home page and in the domain switcher.

7. **Import tables from a database (D49).** Switch the domain back to `finance_accounting`, open the `erp_core` source system, then the "Connection and tables" tab. The form asks for the database type (SQL Server, Oracle, PostgreSQL, MySQL, Teradata or SQLite, with the sign-in each supports, D55); for the demo keep "Sample database" and click "Use the sample database" (a local SQLite file, no server needed): 28 tables in 5 schemas are listed, and 25 are already in PRISM. Tick "Select all new tables" (the three `treasury` tables) and click "Import, publish and run": each table gets a drafted spec, is published and loads.

8. **Run a database object, then load only the changes.** Open `vendor_invoice` (Ctrl+K, type `vendor`) and click Run now: the table is extracted to landing and loads 40 rows. Run now again: "no rows changed" since the watermark. Back on "Connection and tables", click "Simulate source changes", then Run now on `vendor_invoice` again: 4 changed rows load (2 new, 2 updated). The datalake card reads "+2 new · 2 changed · 0 unchanged" (the 2 replaced versions are kept, closed) and base has 42.

9. **Other source types (D53).** Click "Onboard a source" again: besides File based and JDBC, the first step offers CDC (Qlik), CDC (AWS DMS), Kafka and Salesforce (Bulk API, AppFlow or Pub/Sub API). Pick Kafka, choose "New source system…" and name it `payment_events`, name the object `payment_event`, give a topic and the column names, and click "Create draft and open the editor". Approve and publish it: the object is in the catalog with its connection details in the spec, and its page says "Run not available yet". JDBC on this step lists the domain's databases ("Import tables") and has the same "Add a database source" form as the domain page: name it `erp_finance_db`, keep "Sample database" and click "Add source" to land on its "Connection and tables" tab.

10. **Models: base from several objects (D50 to D52, D54).** First run Sample 1 on `adyen_settlement_detail` (open it from the `adyen` system, pick Sample 1, Run now). Click "Models: base and master" in the sidebar. A model opens in a five-step wizard: Target, Inputs, Build, Verify, Review and publish.
   - Open `settlement_entry` (Adyen entries joined to the currency table, built visually). It opens on "Review and publish" with its 13 target columns. Click "Verify": the Adyen input reads its datalake data and an input with no data yet uses a synthetic sample, which the page labels. See the join warning, the tests, and "View output data" or "View SQL". Back on "Review and publish", click "Run locally": `base.settlement_entry` is built (40 rows) and the Runs card shows it.
   - Open `gl_journal_entry` (three JDBC tables, built in SQL). Verify, then Run locally (20 rows).
   - Click "New model", name it `journal_by_cost_center`, Next, search and add `gl_journal_line`, `gl_account` and `cost_center`, Next, click "Suggest joins and columns", Next to Verify, Next to "Review and publish". Save draft, Publish, then Run locally. With an LLM connection, "Ask the agent" on the Build step lets you pick a skill and describe the table instead.

11. **Activity log.** Click "Activity log" in the sidebar: sign-ins, the new domain, spec drafts and pipeline runs, newest first.

Shorter paths for practice: the four Adyen samples (open `adyen_settlement_detail`: Sample 1 loads and reconciles, Sample 2 is skipped as duplicates, Sample 3 stops on a new column that you accept in the spec editor and rerun, Sample 4 stops at staging with failing rows on the Tests tab), and `python -m prism demo` from the command line.

Regenerate the two payout files with `python -m data.synthetic.payouts` and the sample database with `python -m data.synthetic.sample_db` (this also undoes "Simulate source changes", so step 8 shows 40 rows again).

"Reset local data" (the ⋯ menu on an object page) clears `landing/`, `warehouse/`, drafts, versions, domains and source systems created from the UI, so the demo starts again from version 1. It keeps `settings.local.yaml` and `.env` (including the sample database connection).

For UI development, run `python -m prism serve` in one terminal and `cd web; npm run dev` in another, then open http://localhost:5173 (Vite proxies `/api` to port 8000). UI tests: `cd web; npm test`.

## Full setup (from week 2)
```bash
cp .env.example .env
cp config.example.yaml config.yaml   # fill in locally; both files are gitignored
make db-up                           # Postgres in Docker
make test
```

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
db/migrations/          Alembic
data/synthetic/         generator and fixtures
tests/                  pytest
```

## Before copying this code anywhere
Run `make scrub`. See "Moving to another organisation's repo" in `docs/plan.md`.
