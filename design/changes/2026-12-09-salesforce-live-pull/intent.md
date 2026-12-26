# Intent: pull real Salesforce records on Run now

- Date: 2026-12-09
- Owner: data engineer in a domain team
- Status: approved 2026-12-09
- Ticket: none

## Problem
With a real org signed in (D111), objects imported for the Bulk API can only be drafted: Run now refuses them, LUMEN's
Bulk steps are not released yet, and AppFlow runs only inside an AWS account. A spec cannot be checked against real
records before it is published, and there is no REST option for small objects.

## Outcome
Run now on a Salesforce Bulk API or REST API object pulls its records from the org, loads staging and datalake, and
the next Run now loads only what changed, deletes included.

## Result checked on one real case
Demo org, object Account imported with the Bulk API and again with the REST API: the first Run now loads 25
records; Change records in the demo org, then pull loads 7 (3 changed, 2 new, 1 deleted, 1 saved without a change)
and leaves 26 current records, with no version for the untouched save.

## Constraints
- D107 (window, overlap, deletes), D110/D111 (connection, refresh token), D112 (IsDeleted rule, keys guard), D114
  (no default fallback); datalake-scd2; company-free; no new dependency.

## Not in this intent
- As a data engineer, I can listen to a Pub/Sub change event channel for a short window locally, so that CDC can be
  tested against a Developer Edition org.
- D107's date-sliced first pull and control table rows locally.

## Open questions
- none
