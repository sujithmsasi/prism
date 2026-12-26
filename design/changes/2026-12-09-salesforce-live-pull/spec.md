# Spec: pull real Salesforce records on Run now

- Intent: `./intent.md` (approved 2026-12-09)
- Status: approved 2026-12-09
- Decisions: D120 (adds); relies on D107, D110, D111, D112, D114

## Design
- Client (`prism/connectors/salesforce/client.py`): `call` (raw, with response headers, 401 renew once),
  `query_pages` (REST query/queryAll, `nextRecordsUrl`), `bulk_query` (job create, poll with growing waits, abort on
  timeout) returning `BulkResult.csv_pages` (`Sforce-Locator`) and `delete`. Transports may offer
  `request_with_headers`.
- Demo org (`mock_org.py`): 25 records per object, a small SOQL subset, REST paging, Bulk jobs, `update`, `touch`,
  `add`, `delete`, `purge`, `demo_changes`, `reset_demo_org`.
- Spec: `api: rest_api`; `deletes: query_all` needs an `IsDeleted` column on Bulk and REST objects too.
- Core (`prism/core/salesforce_pull.py`): run options, SOQL window, value formats, landing parts, load through
  `run_file`, watermark file, keys snapshot through `appflow.apply_keys`.
- Catalog: Bulk and REST objects run locally; options and dispatch; delete forgets the watermark.
- Routing: `salesforce_rest` adapter, no template, never the default.
- UI: REST API in the import list and the editor's API select; a note on what Run now does for Bulk and REST.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | the demo org | REST query of 25 Accounts, pages of 10 | 3 pages; queryAll also returns a deleted record |
| A2 | test | the demo org | a Bulk query job | polled with growing waits, 3 CSV pages by locator, job deleted |
| A3 | test | a failing or overlong Bulk job | run it | a clear error; an overlong job is aborted |
| A4 | test | Account imported with bulk_api, then rest_api | Run now, again, demo changes | 25 loaded; nothing new; 7 loaded, 26 current, the touched record adds no version |
| A5 | test | a full extract | a record purged in the org, Run now | its datalake version is closed |
| A6 | test | deletes key_compare | a record purged, Compare Ids | one record closed |
| A7 | test | part_rows 10 | Run now | 3 parts |
| A8 | test | a Bulk failure after a pull | Run now | error, watermark unchanged |
| A9 | test | AppFlow and Pub/Sub objects | run options | AppFlow still simulates; Pub/Sub still does not run |
| A10 | ui | the running app on the demo org | import Account with the REST API, publish, Run now | the run lists 25 records loaded with the REST API |

## Tests to write first
- A1 to A9: `tests/test_salesforce_pull.py`; `pullsRecords` in `web/src/editor/model.test.ts`.
