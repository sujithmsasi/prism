# Intent: Build workflows that chain loads, models and checks

- Date: 2026-12-09
- Owner: data engineer in a domain team
- Status: approved 2026-12-09 (design D94)
- Ticket: none

## Problem
A master table depends on several loads and base models, a quality check and sometimes a month-end step. Today
that order lives in a scheduler folder and in the head of whoever wrote it: nothing checks that a model runs
after the load it reads, and conditions such as "only at month end" or "tell on-call when the master fails" are
scattered across scripts.

## Outcome
On a Workflows page, a person builds a graph of object loads, run groups, models, waits, gates, branches and
notifications with forms, sees the order PRISM works out (including dependencies it derives from reads and
writes), saves and publishes it as a spec, and runs it locally for a business date with each step's result.

## Result checked on one real case
`card_activity_daily` (APS transactions and cards, the card transaction base model, the merchant activity master,
a gate, a month-end branch and an on-call notification) runs locally for 2026-11-30 on the APS sample database:
seven steps succeed, the on-call notification is skipped because its condition is false.

## Constraints
- D94 design, D115 models; no new dependencies; conditions parsed, never `eval`'d.
- Rendering to Control-M (D95) is a later slice; this one stays local.

## Not in this intent
- As a domain engineer, I publish a workflow to Control-M as parameter fragments and a Jobs-as-Code folder.
- As a domain engineer, retries and timeouts apply in local runs.

## Open questions
- Listed under D117 in `docs/decisions.md`.
