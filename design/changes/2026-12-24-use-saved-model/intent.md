# Intent: go on from a model a person fixed, without a new agent build

- Date: 2026-12-24
- Owner: data engineer who builds a model from a request
- Status: approved 2026-12-24 (the plan, on a decision card)
- Ticket: none

## Problem
"Here it is built and verified, but it started from a request, so the only way is to go back to the request page, and build again and verify."
The model was fixed and checked on the model page. The request still waited at Build, with old review points open. The easy button there started a new agent build.

## Outcome
A person takes the model they saved on the model page into its request, and goes on to Verify, with no new agent build.

## Result checked on one real case
The synthetic `card_transaction` change request at Build. A person edits the SQL on the model page and saves. They press "Use this model in REQ-1". The request shows the edit, closes the review point the edit fixed, keeps the other one open, and the SQL on disk is the same as before.

## Constraints
- The request's own checks, and the approval by another person, stay (D167, D168).
- One agent look per change, not a loop (D168). Only one action at a time on a request (D172).
- plain-language, thin-front-ends.

## Not in this intent
- As a data engineer, I can publish a changed model under a new name from its change request.
- As a reviewer, I can see that PRISM itself checked a line about the table name.

## Open questions
- None
