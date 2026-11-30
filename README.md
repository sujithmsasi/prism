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

Other commands: `python -m prism validate`, `fmt [--check]`, `schema`, `generate`, `land <file>`, `run [files] [--force]`, `show --layer base --limit 10`.

Settings come from `config.yaml` if present, otherwise `config.example.yaml`. Landing column names are set there under `landing_columns`.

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
prism/api/              FastAPI (thin)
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
