---
name: spec
description: Use after an intent is approved, before code. Write design/changes/<date>-<slug>/spec.md from the template with numbered acceptance lines a verifier can walk in the running app.
---
# Spec: how the approved intent will work, and how we will know

Template: `design/templates/spec.md`. Output: `spec.md` beside the approved `intent.md`.

## Steps
1. Re-read the intent; the spec serves its one outcome and nothing in "Not in this intent".
2. Name the design: spec fields, core functions, API routes, UI screens, engine behaviour. Reuse what
   `analysis/repo-map.md` lists before adding modules.
3. Write **acceptance lines** `A1`, `A2`, ...: each is one observable check with a given state, an action and an
   expected result, written so the verifier agent can run it without asking. Mark each `ui`, `api`, `cli` or `test`.
4. Name the tests to write first (file and test name) for each acceptance line.
5. List decisions to add (`docs/decisions.md`, next number) and any dependency to ask about.
6. Then write `plan.md` from `design/templates/plan.md`: ordered small commits, failing tests first.

## Acceptance lines that work
- "Given the seeded `aps.paninfo` with one changed row, when Run now runs on the local engine, the datalake shows
  2 versions for that key and `latest_row_indicator` = `Y` on the new one." (observable, exact)
- Not: "SCD2 works", "the page looks right", "performance is fine".
