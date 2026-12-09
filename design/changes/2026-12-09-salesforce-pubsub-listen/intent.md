# Intent: try Salesforce change data capture locally

- Date: 2026-12-09
- Owner: data engineer in a domain team
- Status: approved 2026-12-09
- Ticket: none

## Problem
Pub/Sub API objects can be imported and published but never run, so there is no way to see a Developer Edition
org's change events land before LUMEN's subscriber (0.5.0) exists, and no clear way to test CDC at all.

## Outcome
With the object selected for Change Data Capture, a short listen from PRISM loads the records edited in Salesforce
during it, deletes included, and the next listen carries on from where the last one stopped.

## Result checked on one real case
Demo org, Account imported with the Pub/Sub API: Pull the whole object loads 25 records; Change records in the demo
org while listening hears 7 events and leaves 26 current records, the touched record with no new version; a second
listen finds nothing new.

## Constraints
- D107 (Pub/Sub design, initial load), D111 (connection), D120 (REST read, value formats); datalake-scd2;
  company-free; new libraries only as an optional extra (approved 2026-12-09: grpcio, protobuf, fastavro).

## Not in this intent
- As a data engineer, I can run a long-lived subscriber in AWS (LUMEN 0.5.0, D107).

## Open questions
- none
