# The change list of a table

A load into the datalake touches a few rows. The change list (D187) writes down which ones, so a later job can work on those rows only. It is off unless an object asks for it.

## Turning it on

Open the object, choose **Edit spec**, and tick **Keep a change list** in the Datalake section. In the spec it is one line:

```yaml
datalake:
  history: scd2
  change_list: true
```

A model needs no setting for it. When it builds only its changed rows, it keeps the same list for its own table,
`<layer>.<model>_changes` (D196, `docs/changed-rows.md`). The rest of this page is about the datalake.

It covers the object's own table and its child tables. The **Runs** tab then shows, for each load, how many keys are new, changed or gone, and which columns changed.

## The table

Each datalake table gets a small table next to it, `datalake.<table>_changes`. Loads only add rows to it. It is split by `load_date`.

| Column | Meaning |
|---|---|
| `key_hash` | The key, the same value as in the datalake table |
| `parent_key_hash` | Child tables only: the key of the record the row came from |
| `change_type` | `I` new, `U` changed, `D` gone, `A` all rows may be new or changed |
| `changed_columns` | For `U`: the source columns with another value than before the load. Blank for the other types |
| `batch_id`, `load_timestamp`, `etl_business_date`, `load_date` | The load. The first three have the names set on Settings > Standards (D182) |

- **One row for each key in a save.** It says what the whole batch did to the key. When a change file has a key five times, the list has it once. A key that came and went in one batch is `D`. A `U` with an empty list of columns means every value is the same as before: the row changed and changed back, or got a new version for another reason, such as a new column that is blank.
- **Only real changes.** A row equal to the current version is not listed. Columns the record hash leaves out, such as a change number or a last-changed time, are not named (D107, D176, D178), and neither are columns that stay in staging (D182).
- **A column that leaves the datalake.** When a column is taken out of the spec, or marked to stay in staging, new versions have it blank. The list names it for each row that had a value in it.
- **Append-only tables** have `I` for each key in the batch, also for a key that was there before.
- **`A` is one row without a key.** It is written when the load cannot give a complete list: the first rows of a table, and the first load after a save that wrote no list, for example because the list was off. So a first load of millions of rows adds one row here for each part, not millions.

## Reading it

A reader keeps two values from its last run: the id of the datalake snapshot it read, and the list position of that snapshot.

1. Take the latest datalake snapshot. Pass over snapshots that only rewrote files (`replace`). Its property `prism.change-list` is the new position: the id of a snapshot of the list.
2. Read the list's rows added after the old position, up to the new one. The list is only added to, so Iceberg's incremental read works on it.
3. Read the whole datalake table instead when one of these is true: there is no old position, the snapshot has no `prism.change-list`, a row of type `A` is in the range, the old datalake snapshot is no longer in the table's history (the table was restored or made again), the old position is no longer in the list's history, or the new position is not after the old one.
4. Read the datalake as of the snapshot of step 1. Save the two new values only after the reader's own table is saved.

A reader must take the position from the datalake, not from the list's own latest snapshot. The next part explains why.

## Why no change is lost

Iceberg saves one table at a time. The list is saved first, and the datalake save after it carries the id of that list snapshot. Both saves of a run can fail:

- **The list save fails.** The load stops, and nothing has moved.
- **The datalake save fails.** The list has rows for changes that are not there. No datalake snapshot points at them, so no reader takes them yet. The next run lists its changes again, and a reader may then find a key twice. It builds that key again, with the same result.

The other order would be unsafe: a datalake save without its list rows is a change that no reader ever sees.

**One load at a time.** All this needs one writer for each table, which is the rule for loads anyway (D91, D94). With two loads at once, the one that saves the datalake last could carry the older position, and a reader that already passed it would miss that load. Step 3 finds this only when the reader comes before the next load.

## Why Iceberg's own change reads are not used

Tested on Spark 4.1.4 and Iceberg 1.11.0, on tables with merge-on-read:

- An incremental read between two snapshots returns only appended files. After a MERGE it returns no rows, and gives no error.
- `create_changelog_view` stops with an error on a table that has delete files.
- Neither says which columns changed.

## Cost

Only objects with the list on pay for it, and only in a load that changed something: one small save more for each table, and Spark reads the old rows of the touched keys. On Spark on a machine with 4 cores, a load of 2 changed keys into a table of 1 million rows and 21 columns took about 2 seconds more (5 to 7 seconds in all, five loads each way).

Old rows are not deleted yet. A row is small (a key and a few names), and the table is split by `load_date`, so deleting old days is cheap when it is needed. Keep the list's snapshots at least as long as the slowest reader may be away. A reader that comes back later reads the whole table once.

## Publishing

LUMEN must write the same table, with the same order of saves. Until a job is on a release that does, PRISM refuses to publish an object with the list on. The first release comes from LUMEN's release files, when one names `spec_field:change_list` (D186). Until then it is 0.9.0, a proposal. `runtime.change_list_since` in `config.yaml` wins over both.

## Not built yet

- Change lists for base, master and mart tables.
- Deleting old rows.
