# Intent: a written plan for Salesforce Bulk API and Pub/Sub API ingestion

- Date: 2026-12-08
- Owner: data engineer in a domain team that reads Salesforce
- Status: approved 2026-12-08 (the owner asked for the write-up, with Step Functions as an optional orchestration)
- Ticket: none

## Problem
"How is the Bulk API Lambda planned?" The owner runs three Lambdas today: one submits a SOQL query for the window
since the last processed time, one checks later whether the result is ready, downloads it and records the query id,
window and status in a control table, and one loads to the datalake on Lambda or Glue by size. They need a cap on
the first big pull, handling for deleted rows (`queryAll` or `IsDeleted`), and to know whether every object supports
that. They have no design for the Pub/Sub API. Step Functions must stay optional and line up with Control-M.

## Outcome
A design page and a numbered decision that the owner and LUMEN's team can build from, covering both methods,
deletes, initial loads, alerts and orchestration.

## Result checked on one real case
Docs only. The page walks the owner's three Lambdas through `docs/salesforce-ingestion.md` section 1 and answers each
of their four questions in "The short answer".

## Constraints
- Source system = business system (D57); the system has one `salesforce` method, and each object picks `api`: `bulk_api`, `pubsub_api` or `appflow` (D104).
- PRISM authors and publishes; LUMEN runs; Control-M schedules through `lumen-launch` (D94, D95); IRIS gates deployments.
- D97's Lambda and Glue split and its limits are reused, not redefined.

## Not in this intent
- As a data engineer, I can onboard a Salesforce object from its describe and run it locally on synthetic files.
- As a data engineer, I can publish a Salesforce object with its Control-M jobs or a Step Functions state machine.
- As LUMEN's team, we ship the `salesforce` connector, the `salesforce_bulk` adapter and the subscriber image.

## Open questions
- OQ1 Is the CDC add-on licensed, and how many entities are selected? -> domain owner
- OQ2 Does Control-M license the AWS Step Functions plug-in? -> platform owner
- OQ3 Which OAuth flow is allowed for integration users? -> platform owner
