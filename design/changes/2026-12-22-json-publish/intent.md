# Intent: publish a JSON object to the domain repository

- Date: 2026-12-22
- Owner: data engineer in a domain team
- Status: approved 2026-12-22
- Ticket: none

## Problem
A large JSON file can be loaded in PRISM, but the publish page only says that no LUMEN release can load it. Nobody can
see what would be deployed, and the LUMEN team has no exact job settings to build against.

## Outcome
The publish page shows the exact files of a JSON object, and publishing opens by itself once the job is on a LUMEN
release that can run them.

## Result checked on one real case
The seeded `customer_mdm.customer`. The engineer opens it, opens the publish preview and sees the job settings, the stack
and why it cannot be published yet. With the job on LUMEN 0.8.0 the same page allows a pull request.

## Constraints
- deploy-through-iris: PRISM opens a pull request and never deploys
- Job settings of every other source keep their shape (D99)
- No new dependency

## Not in this intent
- The LUMEN side: reading, splitting and loading in AWS
- JSON objects in a published run group
- Publishing a REST API object (D176, `rest_pull`)

## Open questions
- OQ1 Which LUMEN release carries `json_split` -> LUMEN team
- OQ2 How a full export shows deleted records in the file with only changes -> owner of the export
