# Spec: Salesforce onboarding from the org, paged list, named connections

- Intent: `./intent.md`
- Decision: D124

## Acceptance lines
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (web) | New object, Bulk API, system signed in | Fetch objects, pick LeadStatus, Full every run, create | no Columns box; object name lead_status; import sent with object and extract |
| A2 | test (web) | A1 | look at Extract; pick an object in PRISM | default reads "Full first pull, then only changes"; "Already in PRISM", create disabled |
| A3 | test (web) | Pub/Sub API | Fetch objects | only objects with a change event channel |
| A4 | test (web) | no saved connection | open New object | asks to sign in first; "type the columns instead" shows Columns |
| A5 | test | import with object and extract | import | the given name; full drops the watermark and loads full_file; a bad or taken name is refused |
| A6 | test (web) | Connection and objects | open | the org's objects are not read; Browse reads them once; 50 per page |
| A7 | test | named connection service_org | sign in, import Account, publish | its own secret; Account imports again; job config names PRISM_CRM_SERVICE_ORG_URL; Run now uses it |
| A8 | test | a connection in use, or unused | remove | refused naming the objects; removed with its secret |
| A9 | test (web) | two connections | switch, browse, import; New object with a connection | calls carry ?connection=service_org |
| A10 | ui | the running app on the demo org | the pages above | as described |
