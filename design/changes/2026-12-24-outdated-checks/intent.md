# Intent: find and remove checks that no longer fit the table

- Date: 2026-12-24
- Owner: data engineer
- Status: draft; reviewed with the pull request
- Ticket: none

## Problem
A request can change the columns of a model. The rules and worked examples of the build before it are kept. Some of them
use columns that are now gone. Each one shows an engine error with no reason, and any one of them stops a run. Rules
must be removed one by one, and a worked example cannot be removed on the model page at all.

## Outcome
The Verify step lists the checks that use columns the table does not have, and names the columns. One click removes them.
Undo brings them back until the draft is saved. A rebuild says which older checks no longer fit.

## Result checked on one real case
A base model whose second request replaced summary columns with source columns. Eleven rules use columns that are gone.
They are listed together and removed in one click.

## Constraints
- thin-front-ends, plain-language, company-free, onboarding-and-models
- D145 (names are checked against the real columns)
- No new dependency

## Not in this intent
- As a data engineer, I can ask the agent to rewrite an old check for the new columns.

## Open questions
- None
