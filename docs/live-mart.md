# Live marts

Decisions: D211, D212 and D213. Code: `prism/core/live_model.py`, `prism/core/waiting.py`, `prism/core/live_job.py`,
`prism/core/model_spec.py`, `web/src/components/LiveMart.tsx`.

A live mart shows a few important numbers minutes after a load. It follows a master or mart that exists already. It does not
wait for that model to run, and it keeps no copy of its logic.

## Make one

1. Open the published master or mart, and choose **Make a live mart**.
2. Tick the columns that name a row, and a few values. Give a filter if only some rows are needed.
3. Save the draft. Look at it and publish it, as any other model.

If you leave out a key column of the model, one row stands for many. The values are then added up, so each value has to be
a number.

PRISM writes this draft:

```yaml
model: merchant_activity_live
layer: mart
freshness_tier: near_real_time
inputs:
- ref: merchant_activity
  alias: m
  kind: model
  read: live                 # work it out now, from the loaded rows
build:
  mode: sql
  sql: SELECT m.merchant_account, m.total_signed_amount FROM m
key: [merchant_account]
load: {pattern: merge, delete_missing: true, run_after_load: true}
```

In a mart that you write yourself, choose **Live, from the newest rows** on an input that is a model.
On an input that is an object, choose **Live, with the rows that wait in staging**.

## What a run does

- PRISM puts the SQL of the followed model inside the SQL of the mart. If that model reads other models, their SQL goes in
  too. So the run reads only objects.
- It uses the **published** version of each model behind it. A draft changes no live number. A model that was never published is
  read from its draft.
- The parameters of a followed model get their default values.
- `:business_date` is the newest date that an object behind the mart was loaded for. So a load after midnight, or a second load
  of an old day, still gives the numbers of the newest day. A run can also get a date of its own.
- **A repeated key stops the run.** A table has one row for each key. If a model behind the mart gives a key twice, its SQL
  gives other totals than its table. The run then fails with the name of that model, and the old rows stay.
- **All rows are built again.** Nothing is added to an old total. So a late, changed or deleted row is right in the next run.
- When no row changed, no save is made in the table.

## Rows that wait in staging

A datalake load of a large table takes minutes. So a load can stop earlier, and a live mart still has its rows.

1. Open the object, and choose **Load to staging only**. The staging tests run as always.
2. The rows wait in staging, and the live marts behind the object run. They have the new rows already.
3. The object page says how many rows wait, and since when.
4. The next **Run now** takes the waiting rows to the datalake first. **Load the waiting rows** does only that.

Each batch goes to the datalake as if it had loaded when it came: in the same order, with the same load time.

- An error, such as a full disk, stops the load. That batch and the ones after it wait on, and the next load tries again.
- A check that fails stops only its own batch, as in any load. The next ones still load. **Run now** then loads that file again, or
  reads those rows from the database again.

| Kind of object | Can its rows wait? |
|---|---|
| Change files (CDC) | Yes. For each key, the last change by the sequence column counts |
| Files with only new and changed rows | Yes. For each key, the row that came last counts |
| Databases with an incremental extract | Yes. The next extract starts after the waiting rows |
| Full files and full extracts | No. Only the datalake load finds the rows that are gone |
| JSON files and objects with child tables | No. Their tables load together |
| Salesforce, REST API, Kafka | Not yet |

- A batch that fails its staging tests is never read.
- A deleted key goes away at once. A change older than the datalake row is left out, as in a load.
- A row without a sequence, such as one of an AWS DMS full load, counts in the order in which it came.
- Rows can wait while the spec or the standard column names change. They then load under the new ones.
- A load can run at the same moment as a live mart. No row then counts twice, and none is missing.
- Columns that stay in staging only are never read.
- Reprocess and the full re-extract always go to the datalake.
- An object with waiting rows, or its source system, cannot get a new name. Load the rows first.
- Each engine has its own staging, so rows wait on the engine that loaded them.

On the command line: `python -m prism run --spec <file> --to staging`, and later `python -m prism run --spec <file> --waiting`.

## After each load

With **Run after each load of an object behind it** on, PRISM runs the published live mart after each good load of an object
behind it. In a run group it runs once, after all members. The load is finished first. If the live mart fails, the load stays
good, the old rows stay, and the page of the mart shows the error.

A load that uses the Spark engine runs the live mart on Spark too.

## The page

The page of a live mart says **Live. Data up to** with a time, and names the model that it follows. The time is the end of
the last load that the run could read. A warning shows when a run takes longer than the time between two refreshes.

The table register flags a live mart with more than 10 values. Each value adds work to every run.

## The end of day check

The draft has one line for each value. It compares the live table with the saved table of the followed model.

| What happened | The word |
|---|---|
| Both have the newest rows, and the values agree | Same |
| The followed model did not run since the last load | Behind: run that model, then check |
| It ran for another business date, and a value differs | Behind: run it for the date that the check names |
| Its last run failed or wrote nothing, and a value differs or newer rows came | Behind: see the runs of that model |
| It ran from a draft | Behind: publish the draft or discard it, and run it again |
| Rows wait in staging, and a value differs | Behind: load the waiting rows, then check |
| Both have the newest rows, and a value differs | Different |

An object with waiting rows of the checked day is Behind too, because its datalake table does not have them yet.

## What is refused, and why

Only a mart can read live, so no table with history is built from numbers that can still change. PRISM names the model and
the reason when the followed model:

- adds rows on each run, or keeps the rows of earlier runs. Its SQL gives only the rows of one run
- has a parameter with no default value
- reads the history or the changes of an input
- has a step that runs in Athena

The mart itself is one SQL text, without steps. Its load is **Merge** with **Remove keys the model no longer produces**, or a full
load.

A followed model can use a merge that keeps rows which its SQL no longer gives. The live mart does not have these
rows. The end of day check then shows the difference.

## API

`POST /api/domains/{domain}/models/{model}/live` with `values`, and if needed `key`, `where` and `name`. It saves a draft.

`POST /api/objects/{domain}/{object}/runs` with `"to": "staging"` stops at staging. `GET .../waiting` gives the waiting batches, and
`POST .../waiting/load` takes them to the datalake.

## Limits

- The numbers can still change during the day. The followed model stays the final one.
- A run checks its own tests, and that no model behind it repeats a key. It does not run the other tests and rules of those
  models.
- A followed model can build only its changed rows, and leave out changes of one input. The live mart has those changes at
  once, so the check says Different until the next full build.
- Verify shows the numbers for today. A run is for the newest date that was loaded.
- When the SQL of a followed model gives no rows, that model can keep its old rows. The live mart then has none.
- The live mart works out every step behind its columns in each run. Follow a simpler model when that takes too long.

## In AWS

Publish writes a normal model job for a live mart. Its SQL already has the followed model inside, so its inputs are objects.
The scheduler starts the job, for example every 5 minutes. Only one run works at a time. The scheduler gives the business date
of the newest load, as PRISM does by itself.

A draft never goes to AWS: publish is refused while a followed model has no published version. The job has a copy of the
followed model's SQL. So after you publish a new version of that model, publish the live mart again too. The preview of the
model names its live marts.

Two more notes are in the publish preview:

- The spec has `read: live`, and maybe `run_after_load`. Check first that your LUMEN release knows these fields.
- LUMEN does not start the mart after a load yet. So the scheduler starts it.

### Do you need waiting rows in AWS?

Mostly not. The Lambda loads staging and the datalake in one run when a batch is small, so the datalake is minutes old. For a
large table, each datalake load starts a Glue job. A file every 5 minutes means 288 jobs a day. Then give the datalake step
its own clock:

1. Open the object, and find **Starts** under Domain repository. Choose **Change start**.
2. Set when the datalake step runs, for example **Every 30 minutes**.
3. Publish the object. Then publish the live marts that the page names.

Only file and change file objects have this choice, and only when their rows can wait in staging. The clock works when the
object runs on Lambda staging. On another engine it does nothing, and the publish preview says so. An object
with this clock, and a live mart that reads it, need a LUMEN release with `input_read:live`. Release 0.13.0 is proposed.
Publish is refused before that. `runtime.live_since` in `config.yaml` changes the release.

### What LUMEN needs

The job config of the object has `split.datalake.every_minutes`. Without it, nothing changes.
- The Lambda loads each file to staging and tests it, as today. A batch that fails its tests does not wait.
- The datalake step runs when this time has passed since its last run and rows wait. A start of the Lambda without a new file
  counts too. The limits of `on_lambda_when` then decide where it runs.
- It takes the batches one by one, oldest first, each with its own load time and business date.
- **Any run that loads both layers takes the waiting batches first.** This is so for a file above `whole_run_on_glue_above_mb`,
  and for the job of a run group. Without this, an old row could come over a newer one.

The job config of the mart has these parts in `compiled`, inside its digest:

| Part | Meaning |
|---|---|
| `sql` | The mart with the followed model inside. It reads each input by its alias, as in any model |
| `key_tests` | For each followed model with one row for each key: SQL that gives one number, `n`. When it is more than 0, the run fails and the old rows stay |
| `live` | Only when rows can wait. One entry for each object whose datalake step has its own clock |

`inputs` says `read: live` for an object in `live`, and `read: current` for the others. One entry of `live`:

| Part | Meaning |
|---|---|
| `alias` | The input that the result of this SQL stands for. The input's filter comes after it |
| `datalake`, `staging` | The two tables |
| `datalake_columns` | The columns of the view `__lake`, with their types. The view has all rows of the datalake table, also old versions |
| `waiting_columns` | The columns of the view `__waiting`. It has the rows of the waiting batches, with the names of today |
| `sequence_column` | The column that orders the changes of a key. Empty when the source has none |
| `sql` | The current rows, with the waiting rows over them |
| `sql_without_flags` | The same, for a table where some rows have no current flag, or that has no such column. It takes longer |

- A column that a table does not have yet is a blank of its type.
- `key_hash` in `__waiting` is made as a load makes it.
- `prism_batch_no` is 1 for the oldest waiting batch, then 2, and so on. `prism_row_no` is the place of the row in its batch.
- Read both tables as of one save. Read the list of waiting batches before and after. When it changed, read all again. Take a
  batch off the list only when the datalake has it, and before the next batch.
- Two entries can be over the same object. Use the same list of batches for both.
- When no batch waits, read the current rows as in any model.

The end of day check compares the mart with the saved table of the followed model. The job does not read that table. So
`day_check.inputs` names it for each alias, with its filter.
