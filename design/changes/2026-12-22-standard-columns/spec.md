# Spec: standard columns, and columns that stay in staging only

- Intent: `./intent.md` (approved 2026-12-22)
- Status: approved 2026-12-22
- Decisions: adds D182; relies on D58, D59, D60, D86, D92, D96, D178

## Design
- Core: `standard_columns` (the list, places, names, earlier names), `Column.staging_only` and `spec.in_datalake()`.
- Engines: tables are built from the list. An older table is renamed and reordered in place at its next load.
- API: `GET` and `PUT /api/settings/standards`.
- UI: Settings > Standards; a Datalake box for each column in the spec editor, also in child tables.
- Publish: `settings.earlier_columns`, and a refusal while a job is on an older LUMEN release.

## Acceptance

| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | ui | Settings | Standards is opened | Every column PRISM adds is listed with its meaning, type and layers |
| A2 | test | All seeded objects and child tables | They load | Each table has the same standard columns in the same places |
| A3 | ui | The customer object in the spec editor | Two columns and one child column are cleared under Datalake | The editor says how many stay in staging, and shows a breaking change; key columns cannot be cleared |
| A4 | ui | That spec, published | The next day loads | Staging has the values. New datalake rows are blank there, old rows keep theirs |
| A5 | ui | Loaded tables | `batch_id` and `latest_row_indicator` get new names on Standards | The Data tab shows the new names at once, and after the next load no row is lost |
| A6 | test | A change only in a left-out column | The file loads | No new version is added |
| A7 | test | A name that is not usable, used twice, or used now or before by another standard column or a source column | It is saved | It is refused in plain words |
| A8 | test | An older table on Spark | It loads after a name change | Order, names and rows are the same as on the local engine |
| A9 | test | A job, its run group or a member on an older LUMEN release | It is published with a left-out column or new names | It is refused with the release it needs. Jobs that load the same table change names together |
| A10 | test | A model on an object with a left-out column | It is built | The column is not offered |

## Tests to write first
- A2, A5, A6, A7, A10: `tests/test_standard_columns.py`; the history fix: `tests/test_datalake_scd2.py`
- A8: `tests/test_spark_engine.py`
- A9: `tests/test_run_groups.py`, `tests/test_standard_columns.py`
- A1, A3: `web/src/pages/standards.test.tsx`

## Standards check
- data-standards, datalake-scd2: names from settings, one list, both engines.
- thin-front-ends: the routes call `settings_store` only.
- specs-from-the-ui: the flag is set in the editor.
- plain-language: labels, help and errors are in the wording check.
- company-free: synthetic customers only.

## Risks and rollback
- Tables change place and names at their next load. This is Iceberg metadata only. Reverting the merge leaves the new
  order, which older code reads by name.
- After a name change, a job in AWS keeps the old names until it is published again.

## Not in this spec
- Own standard columns, another order, and removing old values.
- Model tables keep the order of their own columns.
