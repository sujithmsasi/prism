# PRISM

A declarative, config-driven data platform prototype. One YAML spec per source object drives ingestion, tests and loading from landing to base; an AI agent drafts specs for a person to approve.

The prototype covers one object end to end: the Adyen Settlement details report (synthetic data) in the `finance_accounting` domain, from landing through staging and datalake to base.

## Start here
- `CLAUDE.md`: rules for Claude Code and for humans
- `docs/plan.md`: scope, architecture, data flow, four-week plan
- `docs/kickoff-prompts.md`: the prompt for each week
- `docs/decisions.md`: decisions and open questions

## Setup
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
prism/engine/           Spark Declarative Pipelines templates, base MERGE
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
