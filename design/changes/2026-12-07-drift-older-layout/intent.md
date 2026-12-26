# Intent: an older file is never stuck behind a schema change

- Date: 2026-12-07
- Owner: data engineer in a domain team
- Status: bug fix, owner reported it from the running app
- Ticket: none

## Problem
"This spec moved to v2 with extra columns, but tested with an old file, schema drift identified and now I am not able
to override it." The flag's draft said "No changes", so Approve had nothing to approve and there was no way past.

## Outcome
A file in a layout the spec published before loads, and any flag that only finds missing columns gives a real choice.

## Result checked on one real case
`finance_accounting.adyen_settlement_detail`: load batch 101, load batch 102 (new column Acquirer Reference), publish
version 2, then reprocess batch 101. It loads, `acquirer_reference` is blank for its rows, the run says the file is in
the layout of spec version 1, and no flag is left open.

## Constraints
- Schema change policy and flags (D21, D44); drafts and publish (D16-D17); SCD2 datalake (D56, D58).
- No new dependencies.

## Not in this intent
- As a domain engineer, LUMEN loads an earlier-layout file in AWS the same way (LUMEN follow-up, D106).
- As a data engineer, I can mark a renamed column so a file with the old name maps onto it.

## Open questions
- None.
