---
name: comprehend
description: Use at the start of every cycle, before writing an intent or touching code. Refresh analysis/repo-map.md so the main flows, modules and risky areas match the code on the base branch.
---
# Comprehend: refresh the repo map before each cycle

Output: `analysis/repo-map.md` (one file, kept current). Read `analysis/README.md` for what belongs there.

## Steps
1. Fetch the base branch (`feature/prism-demo`) and note its commit in the map's header.
2. List modules: `prism/core`, `prism/engine`, `prism/connectors`, `prism/api`, `prism/cli.py`, `web/src/pages`.
   Every Python module in core, engine and connectors gets one line (its docstring's first sentence is a start).
   `tests/test_sdlc_kit.py` fails when one is missing.
3. Walk each main flow end to end in the code (onboard, run, CDC, models, publish, run groups, assistant and
   query, settings) and correct any step that moved.
4. Update **Risky areas**: large or central files, code only tested when Spark is present, anything that writes
   outside the warehouse (GitHub, `.env`, local stores), one-time migrations, and standards the code or docs break.
5. Read the decisions added since the last refresh (`docs/decisions.md`) and add what changes the map.
6. Commit the map on its own (`Refresh repo map at <commit>`), before the cycle's other commits.

## Keep it useful
- Facts a newcomer needs to find their way, with file paths. No history, no copied code.
- Under about 250 lines. If a section grows, link the `docs/*.md` page instead.
- Never "probably": if you did not read it, leave it out or mark it "not checked".
