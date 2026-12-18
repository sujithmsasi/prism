# Intent: a request follows the reviewer's corrections and today's catalog

- Date: 2026-12-18
- Owner: product owner for PRISM
- Status: approved 2026-12-18
- Ticket: none

## Problem
A base model request for Adyen payments and refunds was tested from the start. The data steward corrected the
intent (a new title and a new target table name) and accepted it. Then:
- spec.md went back to the agent's first title and table name, and a flag asked which name to use;
- a flag said two of the three inputs were not in the catalog, although both had been onboarded and loaded
  (they were onboarded after the intent was drafted, and nothing looked again);
- the request kept an input that was later replaced, so the build found no loaded inputs and failed;
- spec flags repeated open questions that another flag already listed;
- a flag named tables and columns, but the reviewer had no way to check them without leaving the request.

## Outcome
The spec, plan and build use the accepted intent with the reviewer's corrections and the catalog as it is now.
Flags do not repeat each other. Every table or column named in a flag, a question or a request file can be
clicked to see its columns, where its rows are loaded and a few masked rows.

## Result checked on one case
A request names `adyen_settlement_detail` and `adyen_new_report`; the second is onboarded while the intent waits
for review. The steward renames the table to `payment_gateway_base`. After accepting: the spec's title and
model are the steward's, `adyen_new_report` is an input, the question about it is answered by PRISM, and the
build saves `payment_gateway_base`.

## Constraints
- plain-language, thin-front-ends, tests-and-verify, decisions-log, company-free.
- No new dependency. Sample rows are masked with the sensitive-data guard (D154).

## Not in this intent
- Renaming a model draft the request already saved.
- Structured edit fields for title, model name and inputs on the request page.

## Open questions
- none
