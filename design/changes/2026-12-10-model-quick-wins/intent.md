# Intent: act on models from the list, find pages from the side bar, start a model from words

- Date: 2026-12-10
- Owner: data engineer in a domain team
- Status: approved 2026-12-10
- Ticket: none

## Problem
The side bar gives no hint of what a page is for. "Models: base and master" names two layers and hides the third
(mart, D94). On the Models list a row can only be opened: models cannot be selected, run together, copied or deleted.
A new model starts on a form (name, layer, inputs) and the agent is the last tab of Build, so the agent reads as an
add-on rather than the way a model is drafted.

## Outcome
Every side-bar item explains itself on hover or focus; Models lists Base, Master and Mart; models can be selected,
run, duplicated, queried and deleted from the list; and a new model can start from a sentence that the agent drafts in
Build, where the agent is the first tab.

## Result checked on one real case
Seeded finance_accounting: open Models, see Base 2, Master 1, Mart 0 in the side bar; hover Query data and read its
tooltip; type "one row per currency with a transaction count" into Describe what you need, press Enter, name the
model, pick onetimetransaction, and the Build step opens on Ask the agent with the sentence in place; back on the list,
tick two models and delete one that nothing reads, see a refusal for one a workflow runs.

## Constraints
- onboarding-and-models (D50, D94): mart rides the same model spec.
- thin-front-ends: delete and counts live in core; the API and the UI only call them.
- company-free, tests-and-verify, decisions-log.
- No new dependency (the tooltip is written in the app).

## Not in this intent
- As a domain team, a request moves through intent, spec, plan, build, verify and evidence in PRISM (Requests space,
  next slice).
- As a reviewer, removing a repo model from a domain repo is a publish pull request (model publish work).
- As an engineer, the Steps builder explains each step in a sentence with rows in and out (later slice).

## Open questions
- None for this slice.
