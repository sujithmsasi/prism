# Intent: the agent's review is done once, and simple fixes are made at once

- Date: 2026-12-20
- Owner: product owner for PRISM
- Status: approved 2026-12-20
- Ticket: none

## Problem
Every Review round, the agent reviewed the model afresh. It raised new points on SQL nobody had changed, so a
request went round and round. Points like "make this check stop the run" went to Build as a rebuild. The agent
could not make them by rebuilding, so the same point came back the next round.

## Outcome
- The agent's suggestions come once, while the model is built. Only points that must be fixed come later.
- A suggestion that only changes a setting is made at once, with no rebuild.
- "Use all suggestions" takes every suggestion in one go.
- Review does not ask again what was decided in Build.

## Constraints
- plain-language, thin-front-ends, tests-and-verify, decisions-log, company-free.
- No new dependency. Builds on D167 (who builds and who reviews).

## Not in this intent
- Roles from directory groups, request types, asset locks (later slices).

## Open questions
- none
