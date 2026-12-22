# Intent: tables for the lists in a REST API answer

- Date: 2026-12-22
- Owner: data engineer in a domain team
- Status: draft
- Ticket: none

## Problem
A list inside an API record is one column of JSON text. People cannot filter, join or count its items without opening
the text first. JSON files already give such a list its own table.

## Outcome
A list in an API answer can have its own table, with the same choice and the same rules as in a JSON file.

## Result checked on one real case
The demo API at New object, REST API. Its `slots` list is suggested as a table. After Publish and Run now, 240 bookings
and 351 slots are loaded. After "Demo: change some records", the changed slots follow.

## Constraints
- D177 (window, watermark, deletes, checks), D178 (child tables), datalake-scd2, specs from the UI (D10)
- No new dependency, no extra API calls, objects onboarded before load as they did

## Not in this intent
- As a data engineer, I can load a list that has its own endpoint for each record
- As a domain team, I can run REST API objects in AWS (needs a LUMEN release)

## Open questions
None.
