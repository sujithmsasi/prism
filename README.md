# PRISM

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
2. the same batch re-sent with rows shuffled loads, and base skips every row as a duplicate;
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

AI spec drafting (optional, D29): install the extra with `python -m pip install -e ".[dev,ai]"`, put `ANTHROPIC_API_KEY=<your key>` in `.env` (copy `.env.example`), and restart `python -m prism serve`. Without a key, "Draft with AI" falls back to the rule-based draft and the editor says why.

AI drafting through Amazon Bedrock with an AWS SSO profile (no Anthropic API key needed):
```powershell
python -m pip install -e ".[dev,ai-bedrock]"   # adds the SDK, boto3 and botocore
aws configure sso                              # once; answer the prompts with your organisation's values:
#   SSO session name:        <session name>
#   SSO start URL:           <your SSO start URL>
#   SSO region:              <sso region>
#   then pick the account and role that may use Bedrock, and set
#   default client region:   <bedrock region>
#   profile name:            <profile name>
aws sso login --profile <profile name>         # again whenever the SSO session expires
```
Then in `.env` set `PRISM_AWS_PROFILE=<profile name>`, and in `config.yaml` (copy `config.example.yaml`) set `llm.provider: bedrock` and `llm.model_id` to the Bedrock model id your account has access to (default `anthropic.claude-opus-5-5`). `llm.region` is optional when the profile has a region. If the model is only enabled through bedrock-runtime, set `llm.bedrock_api: invoke` (and use the inference profile id your account lists). Restart `python -m prism serve`. When the SSO session has expired, the editor's notice says to run `aws sso login --profile <profile name>`; run it and click Draft with AI again.

Two-file pipeline demo (about three minutes), with the committed synthetic files in `data/demo/`:
1. Click "Onboard a source object", then "Choose file" and pick `data/demo/payouts_v1.csv`. Review the profile and click "Draft with AI and open the editor" (or "Rule-based draft"). The editor shows the AI's rationale above the form; review the names, key and tests.
2. Approve, then Publish version 1. Click "Go to the object and run", then Run now: the file loads to base.
3. Click "Upload file and run" and pick `data/demo/payouts_v2_new_column.csv`: the new column `Bank Country` is flagged and the load stops before staging.
4. Click "Review in spec editor": the column is already added. Approve, then Publish version 2.
5. Click "Go to the object and run", then Run now (the uploaded v2 file is selected): it loads, and Data shows `bank_country`.

Regenerate the two files with `python -m data.synthetic.payouts`.

Full demo path (about five minutes):
1. Open the domain page, then the `adyen_settlement_detail` object.
2. Run Sample 1 (clean): it loads and reconciles; see the pipeline strip, Tests and Data.
3. Run Sample 2 (re-sent): base skips every row as a duplicate.
4. Run Sample 3 (extra column): stopped before staging; a schema change is flagged.
5. Click "Review in spec editor": the new column is already added. Save draft, Approve, then Publish version 2.
6. Click "Go to the object and run", run Sample 3 again: it loads, and Data shows `acquirer_reference`.
7. Run Sample 4 (bad data): stopped at staging; the Tests tab lists the failing rows.
8. Onboard a new object: click "Onboard a source object", then "Use the synthetic payout sample" (or upload a synthetic CSV). Review the profile, click "Draft with AI and open the editor", Approve, Publish version 1, then "Go to the object and run" and Run now.

"Reset local data" (the ⋯ menu) clears `landing/`, `warehouse/`, drafts and versions published from the UI, so the demo starts again from version 1.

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
prism/connectors/       file_csv
prism/engine/           engines: local Iceberg (PyIceberg) now, Spark Declarative Pipelines next
prism/api/              FastAPI (thin); serves the built UI too
prism/mcp/              MCP server (thin)
prism/agents/onboard/   onboard agent and skill loader
web/                    React app
specs/                  one YAML per object
skills/                 playbooks the agent loads by rule
db/migrations/          Alembic
data/synthetic/         generator and fixtures
tests/                  pytest
```

## Before copying this code anywhere
Run `make scrub`. See "Moving to another organisation's repo" in `docs/plan.md`.
