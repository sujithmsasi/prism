# Intent: Salesforce objects load through Amazon AppFlow end to end

- Date: 2026-12-09
- Owner: data engineer in a domain team
- Status: approved 2026-12-09
- Ticket: none

## Problem
Onboarding offers Salesforce "AppFlow" as an API, but nothing stands behind it: the spec holds only a flow name,
publish refuses the `appflow` engine for want of a template, and an AppFlow object cannot run locally.

## Outcome
A Salesforce object with `api: appflow` is imported from the org's describe, published as a stack that holds the
AppFlow flow and its load, loaded by LUMEN from what AppFlow writes, and run locally on simulated AppFlow output.

## Result checked on one real case
Demo org `crm.Opportunity` imported with AppFlow: publish renders an Active scheduled flow, an initial flow, a keys
flow, the split load and the flow-run rule; Run now loads the initial run (40 rows), then a run with changes, a new
record and an `IsDeleted` row, then a keys snapshot that closes a record deleted for good.

## Constraints
- D97 split, D107 deletes and guard, D110 connection and describe, D96 job config re-render, D90 capabilities.
- No secrets in templates; no new dependencies; nothing calls AWS from PRISM.

## Not in this intent
- As a domain engineer, LUMEN runs the `appflow` adapter in AWS (LUMEN follow-up, proposed 0.4.0).
- As an operator, Control-M starts on-demand flows through `lumen-launch target = appflow` (waits on `lumen-launch`).

## Open questions
- Listed under D112 in `docs/decisions.md`.
