# Spec: tables for the lists in a REST API answer

- Intent: `./intent.md`
- Status: draft
- Decisions: adds D179; relies on D107, D154, D177, D178

## Design
- Spec: `child_tables` and `columns[].pick` are allowed for `rest_api`. Old specs load unchanged.
- Core: `core/rest_tables` loads one window with `json_source.TableLoad`; `rest_source` keeps the sample's records and
  drafts the tables (`json_onboard.record_lists`); `rest_pull` picks the loader
- API: `POST .../rest/lists` answers what each list becomes; `/rest/draft` takes `lists`
- UI: the list choices and found tables of JSON onboarding move to `JsonLists.tsx`, used by both pages; the editor's
  tables card and the run's counts by table also show for REST API objects
- Engines: the same rows through the same engine calls as JSON files

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | ui | the demo API | Try it | the list is suggested as a table, with its columns |
| A2 | ui | the same page | the list is set to one column, then back | the fields and the table follow, with no API call |
| A3 | ui | the drafted object | publish, then Run now | both tables are loaded, the run shows the counts of each |
| A4 | test | a loaded object | an item goes, a record is marked deleted, a record is gone from a full pull | its rows are closed, others stay |
| A5 | test | more than 5% of the records gone | full pull | nothing is closed in any table |
| A6 | test | a wrong value inside an item | run, then run again with it corrected | the window does not move, then all rows load once |
| A7 | test | a new field inside an item | two runs | it is flagged once, and accepting it adds a column to that table |
| A8 | test | a list inside a list item, times without a zone | load | both tables are right, times are in UTC |
| A9 | test | a list of guest emails | draft with AI | the AI sees nothing of the list, its columns get a label |
| A10 | test | an object with tables | rename, delete | its tables go with it |

## Tests to write first
- A1 to A10: `tests/test_rest_child_tables.py`, `tests/test_rest_api_source.py`, `web/src/pages/restApi.test.tsx`

## Standards check
- datalake-scd2, plain-language, thin-front-ends, specs-from-the-ui, engines-and-providers: followed
