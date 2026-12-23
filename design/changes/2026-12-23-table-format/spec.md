# Spec: choose Iceberg format 3 for a table, with a clear warning

- Intent: `./intent.md` (approved 2026-12-23)
- Status: approved 2026-12-23
- Decisions: D198

## Design
- **Spec fields**: `datalake.table_format` on an object and `load.table_format` on a model, `2` (default) or `3`. The
  default is left out of the YAML and the digest. Format 3 is refused where nothing merges, because it brings no gain
  there: an object with `history: append`, and a model whose load is not `merge`.
- **Which tables**: the tables that a load merges into, so the datalake table, its child tables, the base table of an
  object, and the table of a model. Staging tables and change lists only get new rows, so they stay in format 2.
- **Spark**: a new table is made in the chosen format. A format 2 table moves with `ALTER TABLE` just before the load, and
  the run says so. A table that is in format 3 stays there whatever the spec says: every write, also a build of all rows,
  uses the higher of the two, and the run gives a warning.
- **Local engine**: it can only write format 2. The run says so and goes on, with the same rows.
- **Publish** is refused, with the reason, when:
  - the LUMEN release of the job does not name `table_format:3`
  - the job writes the datalake on Lambda only, or runs on Glue older than 5.1
  - a model of the same domain reads the table in an Athena step
- **Lambda and Glue split**: the datalake step of a format 3 object always runs on Glue. Its limits for Lambda are 0.
- **After 3, back to 2**: a version published with format 3 counts for good in the rules for Lambda, Glue and Athena.
- **UI**: one choice, **Table format**, beside the change list on the object page and beside **Rebuild** in the model
  designer. Picking 3 opens the warning, with a box to tick. Only the tick changes the spec. The pull request also shows
  the warning.
- **Approval**: for an object, 2 to 3 is a breaking change, so the approver confirms it.
- **API**: the spec routes carry the field. `GET /api/domains/{domain}/table-format/{kind}/{name}` gives the warning, the
  format each table has now, and the models that read it in an Athena step.

The warning:

> A table cannot go back from format 3 to format 2.
> People who use the normal Athena engine cannot read this table any more. A load that runs on Lambda cannot write it.
> The next run on Spark moves the table, also a run of a draft.
> Ask the people who read this table first. Format 3 is worth it only for a table that merges many times a day.

## Acceptance

| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | the seeded specs | they are loaded and saved | their YAML and digests are the same as before |
| A2 | ui | the designer of `card_transaction` | the engineer picks **Format 3** | the warning shows, and the model changes only after the tick |
| A3 | test | a model table in format 2 on Spark | the spec says 3 and the model runs | the table is in format 3, with the rows a format 2 twin has. The run says that it moved |
| A4 | test | an object with history on Spark, in format 3 | a second file loads | the history is the same as in a format 2 twin |
| A5 | test | a table in format 3 | the spec says 2, and all rows are built | the run succeeds, the table stays in 3, and a warning says why |
| A6 | test | a base model and a master in format 3, both `rebuild: changed` | the base changes twice | the master has the rows of a full build |
| A7 | ui | the table of A3 | it is opened in Query | the rows and the row count are right |
| A8 | test | the local engine | an object with format 3 loads | the load succeeds in format 2, and the run says so |
| A9 | api | a job on a LUMEN release without `table_format:3`, or on Lambda, or an Athena step that reads the table | publish is asked for | it is refused, and the reason names the cause |
| A10 | test | an object with `history: append`, a model with `pattern: full` | format 3 is saved | it is refused with the reason |

## Tests to write first
- A1, A10: `tests/test_table_format.py` (spec)
- A3 to A9: `tests/test_table_format.py` (A3 to A7 need Spark)
- A2: `web/src/components/tableFormat.test.tsx`

## Standards check
- data-standards: tables stay Iceberg, merge-on-read
- datalake-scd2: the columns and the rows of the history do not change
- engines-and-providers: one spec for both engines; the local engine says what it cannot do
- specs-from-the-ui, plain-language: one choice, with the warning above
- deploy-through-iris: publish opens a pull request, which carries the warning

## Risks and rollback
- The move is one-way for each table. To go back, delete the table and load it again, or build it under a new name.
  The saved places of models that read it are then gone, so they build all rows once.
- Someone outside PRISM may read the table with the normal Athena engine. PRISM cannot see that, so the warning asks.
- Reverting the change in PRISM leaves tables in format 3. A model in format 3 then fails on a build of all rows.

## Not in this spec
See "Not in this intent".
