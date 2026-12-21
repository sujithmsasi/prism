# Intent: only the person who holds an asset's lock changes it

- Date: 2026-12-20
- Owner: product owner for PRISM
- Status: approved 2026-12-20
- Ticket: none

## Problem
Anyone signed in could edit a published ingestion object, model, run group or workflow, or a draft someone else
was working on. Two changes could mix, and a change could reach the published asset without a request.

## Outcome
- A published asset is read-only for everyone. Only a request changes a model; the area lead opens an ingestion
  object, run group or workflow for a named engineer until requests cover them.
- A new asset is locked to the person who creates it until its first publish.
- The asset page says who holds the lock and since when, and offers Ask for a change, Hand over and Release.
- Every way to change an asset checks the lock in core.

## Constraints
- plain-language, thin-front-ends, tests-and-verify, decisions-log, company-free. No new dependency.
- Locks hold only when roles are on (D169); the old rules stay with the PRISM sign-in users.

## Not in this intent
- Ingestion requests. Reminders for idle locks. Locks on domain and source system settings.

## Open questions
- none
