# Kickoff prompts for Claude Code

Start every session the same way, in plan mode:

> Read CLAUDE.md, docs/plan.md and docs/decisions.md. We are in week N. Show me the unticked tasks for this week and propose a plan for the next one. Don't write code until I approve.

## Week 1: Spec and engine
> Design the Pydantic spec models in prism/core so that specs/finance_accounting/adyen_settlement_detail.yaml validates, including description fields and the domain spec model for specs/<domain>/_domain.yaml. Add the canonical YAML writer with a round-trip test and a JSON Schema export. Then build the synthetic generator in data/synthetic (seeded, with the four fixture files from the plan), the file_csv connector with landing columns and the schema-change check, and an end-to-end run from landing to base on local Iceberg with row-count reconciliation. Write the tests first. Propose dependencies before adding them.

## Week 2: Metadata, API and the first screens
> Add the metadata database: SQLAlchemy models and Alembic migrations for the tables in docs/plan.md, including spec_draft, sample_file and job, and a `prism publish` command. In prism/core, build the spec lifecycle (draft, validate, approve, publish, discard) with the local_git store and change classification, the profiler, the rule-based drafter and a simple job runner. Add FastAPI routes for the read views plus domain and source system drafts, approve, publish and jobs. Then scaffold web/ with Vite, React and TypeScript (Tailwind, shadcn/ui, TanStack Query, React Flow) and build the domain home, the read-only object page, and the domain and source system forms. Propose any new dependency before adding it.

## Week 3: Spec editor and onboarding without AI
> Add the FastAPI routes for samples, profiling, object drafts, generated YAML, diff and runs. Build the spec editor in web/ as described in docs/plan.md: sections, column grid, key order, tests, live YAML preview, diff against the published version, field-level errors from the API and the change class. Build the onboard wizard (steps 1 to 7) on top of it with the rule-based drafter, add Edit spec and Run now to the object page, and cover the editor with Vitest and the wizard with one Playwright smoke test. Propose the editor dependencies (React Hook Form, TanStack Table, openapi-typescript) before adding them. The gate: onboard the clean fixture from the UI with no hand-written YAML.

## Week 4: MCP, agent and demo
> Build the MCP server in prism/mcp with the official MCP Python SDK, exposing the nine tools in docs/plan.md as thin wrappers over prism/core, with the guardrails listed there; draft_spec saves a draft and never approves or publishes. Complete the three skills and build the onboard agent in prism/agents/onboard with Strands, using the provider from config.yaml, loading skills by rule and retrying until the spec validates; register it behind the core drafter interface so the wizard's Draft with AI uses it. Log every tool call to agent_action. Then add the schema-change banner (Accept opens the spec editor with the change applied), the payout-balance business test, and scripts/demo.sh that resets to an empty database and walks through the demo steps in docs/plan.md.

## Before any copy out of this repo
> Run make scrub and fix everything it reports. Then list every config value someone will need to set in a new environment.
