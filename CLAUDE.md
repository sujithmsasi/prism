# PRISM prototype

PRISM is a declarative, config-driven data platform prototype. One YAML spec per source object drives ingestion, testing and loading from landing to the datalake, model specs build base, master and mart on top, and an AI agent drafts those specs for a person to approve.

Before starting any milestone, read `docs/plan.md`. Kickoff prompts are in `docs/kickoff-prompts.md`. Record every design decision in `docs/decisions.md`.

## Prototype scope
- Domain: `finance_accounting`. Source: the Adyen Settlement details report (a public format), as CSV.
- Layers: landing (files) → staging → datalake → base → master → mart. Base, master and mart are built as models on one model spec (D50, D94, D132).
- Synthetic data only, produced by `data/synthetic/`. Never use real payment files.

## Architecture rules
- All logic lives in `prism/core` and `prism/connectors`. `prism/api` (FastAPI), `prism/mcp` (MCP server) and `prism/agents` stay thin: they call core and nothing else.
- Specs are YAML under `specs/<domain>/`, validated by Pydantic models in `prism/core`. Generated code is never hand-edited.
- The React app in `web/` talks only to FastAPI, never to the database or Spark.
- Engine: Spark Declarative Pipelines on PySpark 4.1, writing Iceberg tables. If SDP cannot express the base MERGE, use a plain PySpark MERGE for base; the spec does not change.
- The LLM provider is configurable (`bedrock` or `anthropic`) through `config.yaml`; no code assumes one.

## Data standards
- Iceberg tables, merge-on-read.
- Landing columns: `batch_id`, `load_timestamp`, `record_hash`, `op_type`, `schema_version`, `source_file`. Names come from config so they can match another organisation's standard later.
- Every row carries `etl_business_date`. Base audit columns: `created_ts`, `updated_ts`. SCD2 (datalake by standard, base when history is `scd2`): `record_effective_date`, `record_expiration_date`, `latest_row_indicator` (Y/N); names come from config.
- These columns are one fixed list with fixed places (`prism/core/standard_columns.py`, Settings > Standards, D182). A source column can be marked `staging_only`; staging always has every column.
- snake_case column names, decimal amounts, UTC timestamps.

## Keep this repo company-free
This code will be copied into another organisation's repo later. Never add:
- company, team or people names, internal hostnames, account IDs, bucket or database names
- personal emails, usernames, home-folder paths or AWS profile names (use env vars)
- LICENSE files or copyright headers

Configuration lives in `.env` and `config.yaml` (both gitignored); commit only the `.example` versions. Personal patterns to scan for (your email, name, username, profile names) go only in `.scrub-patterns`, which is gitignored. Run `make scrub` before copying anything out of this repo; it fails when `.scrub-patterns` is missing.

## Delivery loop (D105)
Each change moves through plan, design, build, test, deploy and maintain, and each stage ends in a reviewed file.
- Standards are skills in `.claude/skills/` (one per standard); follow every one that applies.
- Before a cycle, refresh `analysis/repo-map.md` (comprehend skill).
- New work starts as `design/changes/<YYYY-MM-DD>-<slug>/intent.md`, then `spec.md` with acceptance lines, then `plan.md` (templates in `design/templates/`).
- Before a pull request, the `reviewer` agent checks the diff against the skills and the `verifier` agent runs `make verify`, walks the acceptance lines in the running app and writes `test-record.md`.

## Working rules
- Plan first for anything bigger than a small fix, and wait for approval before large changes.
- Tests first. Every change ships with pytest tests (Vitest for `web/`). For bugs, commit the failing test first, then the fix.
- Before saying done, run `make verify` (without make, e.g. on Windows: `python scripts/verify.py`) and paste the output: the summary block from `PRISM verify summary` to `RESULT:`. Only `RESULT: PASS` is done. A check nobody saw run is "not observed", never a pass; say so plainly.
- Every word a person reads in PRISM (labels, help, errors, agent prompts) is plain English: short sentences, common words, Indian English spelling (skill `plain-language`, D142).
- Ask before adding a dependency, and say why it is needed.
- Small commits with clear messages; one pull request per slice, on a `feature/` branch.
- Never commit secrets, `.env`, `config.yaml`, or anything under `warehouse/` or `landing/`.
