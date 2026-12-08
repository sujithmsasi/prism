# Intent: Salesforce objects are imported from a live connection, not typed in

- Date: 2026-12-08
- Owner: data engineer in a domain team
- Status: approved 2026-12-08
- Ticket: none

## Problem
Onboarding a Salesforce object asks for its API name and a column list typed by hand or a sample CSV. An org can
describe every object and field, so copying them into PRISM is slow and error-prone. In AWS the runtime needs the
same sign-in, kept in Secrets Manager.

## Outcome
On a source system with a Salesforce method, a person enters the connection once, PRISM signs in with OAuth (and
signs in again when a token is refused), lists the org's objects and imports the chosen ones as drafted specs with
typed columns, key, watermark and delete mode. The job config names the Secrets Manager secret; no secret reaches a
spec, the repo or a log.

## Result checked on one real case
The demo org: add system `crm` with Salesforce, Use the demo org, Test connection (7 queryable objects), import
Account (Bulk API) and Invoice__c (Pub/Sub API). The Account draft is valid with key `id`, watermark
`system_modstamp`, `deletes: query_all` and BillingAddress left out; the Invoice draft has channel
`/data/Invoice__ChangeEvent`.

## Constraints
- source-system-and-method (D57, D104), Salesforce design (D107), JDBC secret pattern (D99), app log masking (D89).
- No new core dependencies; HTTP through the standard library; JWT signing through the optional `salesforce-jwt` extra. Synthetic data only; no real org in tests.

## Not in this intent
- As a domain engineer, LUMEN signs in with the same secret and runs Bulk API extracts (LUMEN 0.4.0).
- Checking which objects are selected for Change Data Capture (Tooling API), and AppFlow objects.

## Open questions
- Which OAuth flow the organisation allows for integration users (platform owner; also in D107's open questions).
