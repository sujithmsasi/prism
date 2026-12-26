---
name: thin-front-ends
description: Use when adding an API route, CLI command, UI page, MCP tool or agent. All logic lives in prism/core and prism/connectors; front ends stay thin and the web app talks only to FastAPI.
---
# One core, thin front ends

Decisions: D2, D10, D15, D23. Code: `prism/api/app.py`, `prism/cli.py`, `prism/mcp/`, `prism/agents/`, `web/src/`.

## Rule
- Logic lives in `prism/core` (and `prism/connectors`, `prism/engine`). `prism/api`, `prism/cli.py`, `prism/mcp`
  and `prism/agents` parse input, call core, and shape the response. Nothing else.
- The React app in `web/` calls FastAPI only (`web/src/api.ts`); never a database, the warehouse or Spark.
- The UI, the CLI, the assistant and any agent must give the same answer because they call the same core function.
- Long steps run as jobs in core; the UI polls.

## Do
- When a route grows an `if` about data, move it into a core function and test that function with pytest.
- Add the API type to `web/src/api.ts` with the route, and a Vitest test for the screen that uses it.

## Do not
- Import `pyiceberg`, `duckdb`, `pyspark` or a connector from `prism/api` or `prism/cli.py`.
- Duplicate a validation rule in TypeScript unless D10's "Revisit if" applies.
