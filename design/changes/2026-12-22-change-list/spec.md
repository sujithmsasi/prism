# Spec: a change list for each datalake table that wants one

- Intent: `./intent.md` (approved 2026-12-22)
- Status: approved 2026-12-22
- Decisions: adds D186; changes the `read: changes` part of D94; relies on D58 to D60, D178, D182

## Design
- Spec fields: `datalake.change_list: true`. Off when left out, and then not written in the YAML. It covers the object
  and its child tables.
- Table: `datalake.<table>_changes`, one row for each key a load touched, only ever added to, split by `load_date`:

| Column | Meaning |
|---|---|
| `key_hash` | the key, as in the datalake |
| `parent_key_hash` | child tables only |
| `change_type` | `I` new, `U` changed, `D` gone, `A` everything may have changed |
| `changed_columns` | for `U`: the source columns the record hash covers whose value is not the same as before. Blank for the other types |
| `batch_id`, `load_timestamp`, `etl_business_date`, `load_date` | the load, under their names in use |

- One row for a key says the net result of its batch, also when a change file has the key more than once. A key that
  came and went in one load is `D`. A `U` with no columns means every value is the same as before.
- `A` is one row with no key. It is written when the list cannot be complete: the first rows of a table, and the first
  load after a save that wrote no list (the switch was off, or another way of loading). A reader then reads the whole
  table. So a first load of millions of rows writes one row here for each part.
- No lost change: the list is saved first. The datalake save after it carries the id of that list snapshot as the
  snapshot property `prism.change-list`. A reader takes the id from the datalake's latest save, and reads the list
  from where it stopped up to that id. If the datalake save fails, the id does not move and the next run writes the
  rows again. A key listed twice is only built twice.
- Core: `prism/core/change_list.py` (names, reading the list by load). Engines: both write the list in
  `merge_datalake`, `close_missing_keys` and `close_rows`; the layout and what counts as a change
  are in `change_list.py`.
- API: `GET /api/objects/{domain}/{name}/changes`.
- UI: a tick box in the Datalake section of the spec editor; the Runs tab shows the list for each load; Query data
  lists the table.
- Publish: refused while the job's LUMEN is older than the release that writes the list (`runtime.change_list_since`,
  0.9.0 proposed).

## Acceptance

| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | an object with the change list off | it loads twice | there is no change list table, and its YAML has no `change_list` |
| A2 | test | the change list on, an empty table | the first load runs | the list has one row, `A` |
| A3 | test | a second load with a new, a changed, an unchanged and (full file) a missing key | it runs on the local engine | the list has `I`, `U` with only the columns that changed, and `D`; nothing for the unchanged key |
| A4 | test | the loads of A2 and A3, and a change file with a key more than once | they run on Spark | the list has the same rows as on the local engine |
| A5 | test | a load whose datalake save fails | it runs again | the failed load moved no position, and the second run lists the changes |
| A6 | test | a save that wrote no list | the next load runs with the list on | it writes `A` |
| A7 | test | a JSON object with child tables | a record loses a list item | the child table's list has `D` with the parent's key |
| A8 | test | an object with a change list | it is renamed, then deleted | the list table goes with it |
| A9 | ui | `payment_in_transit` | the box is ticked, the version published and two files loaded | the Runs tab shows the changes of each load |
| A10 | api | the object of A9 | `GET .../changes` | new, changed and gone keys for each load, and how often each column changed |
| A11 | test | an object with the change list on | it is published to a job on LUMEN 0.3.0 | publish is refused and names the release that is needed |

## Tests to write first
- A1 to A3, A5 to A8, A10: `tests/test_change_list.py`; A4: the same file, marked `spark`
- A9: Vitest for the tick box and the Runs tab; A11: `tests/test_change_list.py`

## Standards check
- data-standards, D182: the load columns come from `standard_columns` and follow a rename in Settings > Standards
- engines-and-providers: the spec is the same for both engines, and a test compares the rows
- deploy-through-iris: PRISM only refuses or prepares the publish; LUMEN writes the list in AWS

## Risks and rollback
- One more small save for each table and load, only when it is on. Switching it off stops it. The table stays, and
  readers see that the datalake's latest save has no list id.
- An object named like another one plus `_changes` would share its table: refused when the version is approved, also
  when the list was turned off and its table is still there.

## Not in this spec
- Reading the list in a model, cleaning old rows, change lists for base, master and mart tables.
