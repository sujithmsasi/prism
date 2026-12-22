# Intent: REST API is its own source, and I can load one from my laptop

- Date: 2026-12-22
- Owner: data engineer in a domain team
- Status: approved 2026-12-22
- Ticket: none

## Problem
A data engineer has an API to read, looks for it in Add source data, and finds only "REST API" inside Salesforce. That
choice works for Salesforce orgs only. The design for a general API (D176) has no screens.

## Outcome
Add source data shows REST API as its own source. An engineer goes from a curl command to loaded rows in the datalake
without writing YAML and without documents.

## Result checked on one real case
Synthetic booking times from the demo API: first run 240 rows, second run closes the old version of each changed record.

## Constraints
- The design in `docs/rest-api-ingestion.md` (D176) holds; this slice builds its steps 1 and 2.
- Standard library only. The existing Salesforce tests pass unchanged.
- No secret in a spec, a log, a saved command or an AI prompt.

## Not in this intent
- As a data engineer, I can publish a REST API object to a domain repository (step 3).
- As a data engineer, I can load very large JSON files (its own change).

## Open questions
- OQ1 How does the first real API sign in, page and filter? -> domain owner. The demo API stands in until then.
