# Intent: a written plan for reading any REST API into the datalake

- Date: 2026-12-21
- Owner: data engineer in a domain team
- Status: draft (write-up only)
- Ticket: none

## Problem
"Ingestion with API, how that can be achieved in AWS? Glue or Lambda?" The first case is a booking times API, and it
is not sure that public documents exist. PRISM reads files, databases, change files and Salesforce, but no general API.

## Outcome
A design page and a numbered decision that an engineer and LUMEN's team can build from. It covers any JSON API, and an
API with no documents.

## Result checked on one real case
Docs only. `docs/rest-api-ingestion.md` takes one synthetic object, `reservations.booking_time`, from a pasted sample to
a scheduled run, and lists what must be asked about the real API.

## Constraints
- Source system = business system (D57); REST API is one more ingestion method (D104).
- PRISM authors and publishes, LUMEN runs, Control-M starts the job by default (D95, D113), IRIS gates deployments.
- The window rules of D107 and D120 and the load split of D97 are reused, not redefined.
- Secrets never sit in a spec, a job config or a log, and PRISM never writes AWS secrets (D111).
- Sample values reach the AI only through the sensitive-data guard (D154).

## Not in this intent
- As a data engineer, I can read an API on my laptop with Run now (slice 1).
- As a data engineer, I can onboard an API from a curl command or a sample response (slice 2).
- As a data engineer, I can publish a REST API object to a domain repository (slice 3).
- As LUMEN's team, we ship the `rest_api` connector and the `rest_pull` runner.

## Open questions
- OQ1 How does the booking times API sign in, page and filter, and which network is it on? -> domain owner
- OQ2 Which LUMEN release carries `rest_pull`: 0.7.0 as proposed, or 0.5.0 beside `salesforce_rest`? -> platform owner
