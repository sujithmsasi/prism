# Spec: REST API as its own source type

- Intent: `./intent.md` (approved 2026-12-22)
- Status: approved 2026-12-22
- Decisions: adds D177; relies on D53, D58, D104, D111, D120, D153, D154, D176

## Design
- Spec fields: `connector: rest_api` with `request`, `response`, `paging`, `window`, `watermark_column`, `recheck`,
  `deletes`, `deleted_when`, `time_zone`. All are new, so old specs load as before.
- Core: `rest_source` (connection, Try it, checks, draft), `rest_curl`, `rest_pull` (Run now), `json_path`,
  `watermarks`; `connectors/http` and `connectors/rest_api`.
- API: `/api/domains/{d}/systems/{s}/rest/...` (connection, curl, sample, try, draft); run options come from core.
- UI: a REST API tile, `RestApiOnboarding`, `RestApiSource` (connection card), the same fields in the spec editor,
  a date range on Run now.
- Engines: the pull writes part files; both engines load them the same way.

## Acceptance

| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | ui | The Finance domain | Add source data is opened | REST API is its own tile beside Salesforce, marked "Runs" |
| A2 | ui | A new source system with the REST API type | "Use the demo API" is clicked | The connection is saved and no key is shown |
| A3 | ui | The demo connection | "Use a demo command", "Read the command", "Try it" | Sign-in, paging, key and date filter say "Checked"; deletes say "Not known yet" |
| A4 | ui | The checked settings, deletes set to `$.status` = `deleted` | The rule-based draft is created, approved and published, then Run now | The run succeeds with 240 rows read |
| A5 | ui | The loaded object | Run now with "Change records in the demo API, then pull" | Changed records get a second version, the deleted one closes, and the new field is noted without stopping the load |
| A6 | ui | The loaded object | Run now with a date range | The run succeeds, and the next "Pull changes" starts from the same saved place as before |
| A7 | test | A curl command with a key | It is read | The key is saved in the connection only; the shown text has `[secret]` |
| A8 | test | An API that ignores the date filter, repeats a page, or returns too few records, or skips one while another comes twice | Try it or Run now | Try it says the check failed; Run now loads nothing |
| A9 | test | A setting changed after Try it | The draft is made | The setting is on the tick list before Approve |
| A10 | test | The same object on Spark | Two pulls, the second with changes | The same current rows as the local engine |
| A11 | api | A REST API object | Publish to a domain repository | It is refused with the release that will carry it |

## Tests to write first
- A1: `tests/test_source_types.py`, `tests/test_navigation.py`, `web/src/pages/systemMethods.test.tsx`
- A2, A3, A7, A8, A9, A11: `tests/test_rest_api_connector.py`, `tests/test_rest_api_source.py`, `web/src/pages/restApi.test.tsx`
- A4, A5, A6, A8, A10: `tests/test_rest_api_pull.py`

## Standards check
- thin-front-ends: routes only call `rest_source` and `catalog`; the web app only shows what they answer.
- source-system-and-method: `rest_api` is a method of a business system.
- datalake-scd2, data-standards: rows load through the existing pipeline, with its audit and history columns.
- specs-from-the-ui: every field can be set on the form; AI only drafts.
- plain-language: labels, help and errors are in the wording check.
- company-free: the demo API and its bookings are synthetic.

## Risks and rollback
- Salesforce uses the shared HTTP call and watermark file now. Its tests pass unchanged. Reverting the merge undoes it.
- Two connectors use `core/json_path.py`; a change there needs both sets of tests.

## Not in this spec
- Publishing, named connections, parallel requests, run groups, child tables from lists.
