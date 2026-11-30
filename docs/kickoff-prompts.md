# Kickoff prompts for Claude Code

Start every session the same way, in plan mode:

> Read CLAUDE.md, docs/plan.md and docs/decisions.md. We are in week N. Show me the unticked tasks for this week and propose a plan for the next one. Don't write code until I approve.

## Week 1: Spec and engine
> Design the Pydantic spec models in prism/core so that specs/finance_accounting/adyen_settlement_detail.yaml validates. Then build the synthetic generator in data/synthetic (seeded, with the four fixture files from the plan), the file_csv connector with landing columns and the schema-change check, and an end-to-end run from landing to base on local Iceberg with row-count reconciliation. Write the tests first. Propose dependencies before adding them.

## Week 2: Metadata and UI
> Add the metadata database: SQLAlchemy models and Alembic migrations for the tables in docs/plan.md, and a `prism publish` command that loads specs from Git into it. Add FastAPI routes for domains, objects, spec, lineage, runs, tests and data. Then scaffold web/ with Vite, React and TypeScript (Tailwind, shadcn/ui, TanStack Query, React Flow) and build the domain home and the object page.

## Week 3: MCP and agent
> Build the MCP server in prism/mcp with the official MCP Python SDK, exposing the nine tools in docs/plan.md as thin wrappers over prism/core, with the guardrails listed there. Then build the onboard agent in prism/agents/onboard with Strands, using the provider from config.yaml, loading skills by rule, and retrying until the spec validates. Log every tool call to agent_action.

## Week 4: Demo ready
> Build the onboard wizard in web/, the schema-change banner with the spec diff, and the payout-balance business test. Then write scripts/demo.sh that resets to an empty database and walks through the five demo steps in docs/plan.md.

## Before any copy out of this repo
> Run make scrub and fix everything it reports. Then list every config value someone will need to set in a new environment.
