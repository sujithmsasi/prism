# Spec: Salesforce objects imported from a live connection

- Intent: `./intent.md` (approved 2026-12-08)
- Status: approved 2026-12-08
- Decisions: D110 (adds); relies on D49, D89, D99, D104, D107

## Design
- Spec fields: `source.deletes` on Salesforce sources (`query_all`, `key_compare`, `none`; `bulk_api` only;
  optional, so existing specs load unchanged).
- Core: `prism/connectors/salesforce/auth.py` (connection JSON, four OAuth flows, JWT assertion, error hints),
  `client.py` (REST session over a swappable transport, 401 renew-and-retry, expiry margin, in-memory token cache,
  describeGlobal, describe, recordCount, COUNT), `mock_org.py` (stand-in org). `prism/core/salesforce_source.py`:
  connection view, save (blank secrets kept, unused fields dropped), demo org, test, list, describe, import.
  `job_bundle.salesforce_block` and `salesforce_notes`; `config.salesforce.api_version`.
- API: `/api/domains/{d}/systems/{s}/salesforce/{connection, connection/demo, connection/test, objects,
  objects/{sobject}, import}`; writes only from this machine, as for database connections.
- UI: Connection and objects tab on the source system page (`SalesforceSource.tsx`); the onboarding wizard points
  Salesforce Bulk and Pub/Sub objects to it.
- Engines: none; Salesforce objects still do not run locally.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | ui | a domain with a new system `crm` (Salesforce) | open Connection and objects, Use the demo org, Test connection | "Signed in with client credentials: 7 queryable objects (API v68.0)" |
| A2 | ui | A1 | filter Standard and custom, select Account, Import as drafts | Account shows "Draft · account"; the draft has key id, watermark system_modstamp, deletes query_all, no billing_address |
| A3 | ui | A1 | Import with Pub/Sub API | only objects with a CDC channel are listed; Invoice__c imports with channel /data/Invoice__ChangeEvent |
| A4 | test | a token refused after two calls | five describe calls | all succeed with three token requests |
| A5 | test | a password-flow org that blocks it | sign in | the message names the 2027-02-20 retirement and the recommended flows |
| A6 | test | a published Salesforce object and a domain repo link | render the job config | `salesforce: {connection: {ref: PRISM_CRM_URL}, api_version: "68.0"}`, no secret, a Secrets Manager note |
| A7 | test | any connection | log at DEBUG | no secret or access token in the log |

## Tests to write first
- A1 to A7: `tests/test_salesforce_source.py`; screen: `web/src/pages/salesforce.test.tsx`.

## Standards check
- source-system-and-method: the connection belongs to the system's `salesforce` method (`connection_ref`).
- specs-from-the-ui: objects are imported and edited from the UI; drafts go through review and publish.
- thin-front-ends: routes call `salesforce_source` only.
- company-free: no org names; `example.my.salesforce.com` and `mock://demo-org` only.
- tests-and-verify: pytest and Vitest; `make verify`.

## Risks and rollback
Only new routes, a new tab and an optional spec field; existing specs and job configs are unchanged (the
`salesforce` block appears only on Salesforce jobs). Rollback: revert the branch; `.env` values stay harmless.

## Not in this spec
LUMEN's runtime sign-in and Bulk extracts; CDC selection checks; AppFlow; size estimates for initial slices.
