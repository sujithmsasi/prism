# Spec: load very large JSON files cheaply

- Intent: `./intent.md`
- Status: draft
- Decisions: adds D178; relies on D56, D58, D64, D97, D103

## Design
In `docs/json-files.md`.
- Spec fields: `source.records_path`, `values`, `keep`, `deleted_when`, `updated_column`; `columns[].pick`;
  `child_tables`. All are optional, so old specs load unchanged.
- Core: `connectors/file_json/` (reader, index, splitter, flatten), `core/json_source`, `core/json_first_load`,
  `core/json_onboard`, `core/json_path`
- API and CLI: sample upload with `partial`, sample profile with `records_path` and `kind`, data preview of child
  tables; commands `json-split` and `json-sample`
- UI: `JsonOnboarding.tsx`, `ChildTables.tsx`, object page run details and table picker
- Engines: local and Spark load the same rows

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | cli | a synthetic 4 GB file with one long list | `json-split` | every record is in a part, memory stays under 200 MB |
| A2 | test | the same records as lines, one list, a list in an object, one after another, gz and zip | split | the same parts |
| A3 | ui | seeded `customer` | run Day 1, then Day 2 | Day 2 reads 302 records, 281 unchanged, 15 loaded, one closed |
| A4 | test | a changed customer with an address removed | load | the row of that address is closed, others stay |
| A5 | test | a file cut off in the middle | run | the run fails with the place, no table changes |
| A6 | test | a load that stops after part 1 | run again | carries on from part 2, no row twice |
| A7 | ui | the synthetic customer sample | onboard | columns, key, kind of record and child tables are suggested, the draft is valid |
| A8 | ui | a file with new attributes | run, then Review in spec editor | the load finishes, the attributes are added as columns |
| A9 | test | both engines, both days | load | the same rows in every table |
| A10 | test | a JSON object, a pinned LUMEN release without it | publish to the domain repository | refused with the reason |
| A11 | ui | a 1 GB `.gz` with about 1000 attributes and 50 tables | onboard | every column and table is in the draft, the editor stays quick |
| A12 | cli | the same file, empty tables | first load | all tables filled in one run, each with one save |
| A13 | cli | the same load, killed halfway | run again | only the missing parts are prepared, no row twice |
| A14 | cli | then a file with only changes | load | changed records get a new version, records not in the file stay open |
| A15 | test | a list inside a list item | load | its own table, joined to its item, rows close when items go |
| A16 | ui | a sample with lists of every shape | set a list to one column, then in the editor back to a table | the draft, the editor and the loaded rows follow the choice |

## Tests to write first
- A1, A2, A5: `tests/test_json_split.py`
- A3 to A6, A10: `tests/test_json_source.py`
- A7, A8: `tests/test_json_onboard.py`, `web/src/pages/json.test.tsx`
- A12, A13: `tests/test_json_first_load.py`
- A9: `tests/test_spark_engine.py -k json`

## Standards check
- datalake-scd2: each child table is a normal SCD2 table with its own key hash
- thin-front-ends: routes and commands only call core
- plain-language: every new text passes `scripts/plain_language.py`
- company-free: the format is described as an MDM export, names and values are invented

## Risks and rollback
- `pipeline.run_file` gains optional arguments; the CSV path is unchanged and its tests pass as before
- The index and the parts sit under `warehouse/_prism/` and can be deleted at any time

## Not in this spec
- The LUMEN side, run groups with JSON members, AI drafts for JSON
