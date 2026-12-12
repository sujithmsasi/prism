# Intent: a leaner, grounded agent

- Date: 2026-12-12
- Owner: product owner for PRISM
- Status: approved 2026-12-12
- Ticket: none

## Problem
The agent can name a column that is not there, or leave out one the model reads, and nothing catches it before
it is saved: a worked example left out `updated_ts`, which the model reads, and was kept with a wrong result.
Nobody can see what the AI costs, how much of each prompt is sent again at full price, or how often its answers
are used. Prompts carry indented JSON, audit columns and whole catalogs the task does not need.

## Outcome
Every name in agent output is checked against the real schema before it is kept; a wrong one goes back to the
agent with the reason, or is shown plainly. Every AI call is logged with tokens, cache use, estimated cost, time
taken and what became of the answer, with a page to read it and a total on each request. The fixed part of each
prompt is cached, and prompts carry only what the task needs.

## Result checked on one real case
A worked example that leaves out a column the model orders by goes back to the agent, which corrects it; the AI
use page shows the call as "Asked again" with the reason, and the request shows its AI total.

## Constraints
- decisions-log, tests-and-verify, thin-front-ends (all logic in `prism/core`), plain-language, company-free.
- Works for both providers (Anthropic API and Bedrock); no new dependency (sqlglot is already in).
- No prompt or reply text in the log.

## Not in this intent
- Masking data sent to the model (slice A of D140); per-feature off switches; memory across requests.

## Open questions
- none
