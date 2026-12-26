# Spec: a few important numbers in a mart are only minutes old, and they agree with the full mart at the end of the day

- Intent: `./intent.md`
- Status: approved 2026-12-24
- Decisions: one new decision for each part, with the next free number when it merges. Relies on D61, D64, D94, D97, D113,
  D158, D183, D196, D204, D205, D209

## The idea
A live mart is a small mart of its own. It names a model that exists already, and a few of its columns:

```yaml
model: merchant_activity_live
layer: mart
freshness_tier: near_real_time
inputs:
- ref: merchant_activity
  alias: m
  kind: model
  read: live                 # new: work it out now, from the newest rows
build:
  mode: sql
  sql: SELECT m.merchant_account, m.total_signed_amount, m.transactions FROM m
key: [merchant_account]
load: {pattern: merge, delete_missing: true, run_after_load: true}      # run_after_load is new
```

`read: live` means two things:

| Input | `read: current` today | `read: live` |
|---|---|---|
| A model | its saved table, from its last run | its SQL is worked out now, over its own inputs, which are also read live |
| An object | the current rows of the datalake | the same rows, with the rows that still wait in staging put over them |

So a live mart does not wait for base and master, and with part 2 it does not wait for the datalake. The logic stays in one
place. When the master is published with new logic, the live mart uses it in its next run.

**It corrects itself.** Every run builds all its rows again from the datalake and the waiting rows. No amount is ever added to
an old total. So a late row, a delete or a corrected row is right in the next run, and there is nothing to clean up.

## What was tested first
Done on 2026-12-24 with small scripts that are not in the repo. All data was synthetic.

| Question | Result |
|---|---|
| Is "datalake with the waiting rows over it" the same as the datalake after it took those rows? Change files with inserts, updates, deletes and old values | 60 random runs, all the same |
| The same, with two files in the wrong order | 49 of 60 the same. In the 11 others the live rows were right, and the datalake was wrong. These are the two limits of D205 |
| Can the SQL of `merchant_activity`, with its 6 steps, be used inside the SQL of a live mart? | Yes, with the same numbers for all 20 merchants |
| How long do totals over 1 crore rows take, with 500 waiting rows over them? | 0.2 to 0.5 seconds. DuckDB, 4 cores, one local Parquet file of 1.4 GB |

What this says:
- **Building all rows is quick enough.** The live mart needs no list of changed rows. That part of D192 is left out here.
- **In AWS, most of the time should be in starting jobs, not in reading rows.** Today up to four start one after another:
  staging, datalake, base and master. For a live mart it is one or two. The time on S3 and on Glue was not measured.
- **Not tested:** Spark for the waiting rows, S3, and a real source.

## Design

### Part 1: a mart that reads a model live
- **Spec fields.** `read: live` on an input, and `load.run_after_load`. Both are left out of the YAML when not used.
- **Only a mart can read live**, so that no table with history is built from rows that are not final.
- **One SQL.** PRISM puts the SQL of the model behind the input into the SQL of the mart, down to the objects. Each inner input
  gets a name of its own, so two models that use the same alias do not mix. Parameters of the inner models get their
  default values. The compiled job then reads only objects, so the model runner of LUMEN 0.3.0 should run it
  without a change. This was not tried in LUMEN.
- **What is refused, with the reason:** an inner model with `pattern: append`, with a parameter that has no default value, that
  reads `history` or `changes`, or that has an Athena step. The same for a merge that keeps rows which the SQL no longer gives.
- **Run after a load.** With `run_after_load`, PRISM runs the live mart after each good load of an object behind it. The load is
  finished first. When the live mart fails, the load stays good, and the page of the mart shows the error.
- **UI.** **Make a live mart** on a published master or mart: tick the key columns and a few values, and give a filter if only
  today is needed. PRISM writes a draft, and a person reviews and publishes it as any model. The page of a live mart says
  "Live. Data up to 10:42" and names the model that it follows.
- **Register.** The flag "a fast model reads a slow table" looks through a live input at the objects behind it. A live mart with
  more than 10 value columns gets a flag, because each run then reads much more.
- **End of day check.** The draft gets one line for each value: the live table against the saved table of the model that it
  follows. When that model has not run since the last load, the word is Behind. This is a new case: until now, Behind means that
  the checked table is the older one. Here it is the table that it is compared with.

### Part 2: read the rows that wait in staging
- **A load can stop at staging.** Run now, the CLI and the API get **Load to staging only**. The staging tests run as always,
  and a batch that fails them is never read. The next normal load, or **Load the waiting rows**, takes all waiting batches
  to the datalake in order. The Spark engine can do this already. The local engine keeps only the last batch today, so it
  has to keep each batch until the datalake has it.
- **A place in the datalake save.** Each datalake save notes which staging save it has read, as a property of the snapshot. A live
  run reads one datalake save, and only the staging rows after its place. So a load at the same moment counts no row twice
  and leaves none out.
- **The rows to use.** Change files: for each key, the last change by the sequence column, if it is newer than the
  row or the delete in the datalake. Other files and incremental extracts: the last row that arrived. A delete takes the key
  away. Columns that stay in staging (D182) are never read.
- **Which objects.** Files, change files and databases that send only new and changed rows. For a full file, a JSON file, or an
  object with child tables, live means the current rows of the datalake, and the page says so.
- The transactions of `merchant_activity` come as a full file each day, so this part is tested with `bank_transfer` and
  `payment_in_transit`, which come as change files.
- **The object page** shows how many batches and rows are waiting, and since when.

### Part 3: AWS
- **Part 1 needs only a start.** The job config of a live mart is a normal model job over objects. Control-M starts it every few
  minutes, or after a load.
- **Waiting rows.** The job config has a `live` block for each object input: the columns, the sequence rule and the SQL that puts the
  waiting rows over the datalake, inside the digest. `split` gets its own clock for the datalake step. A LUMEN release has to name
  the capability `input_read:live`. Until then, publish is refused only for a mart that needs waiting rows.
- **Ask to LUMEN:** run the live mart after the staging step, one run at a time, and note the place in the datalake save. The
  release is LUMEN's to say. 0.13.0 is proposed, after the end of day check in 0.12.0.

## When is part 2 needed?
In AWS, small batches go to staging and to the datalake in the same Lambda run (D97). For these tables part 1 is enough, and
the datalake is only minutes old. Part 2 helps when the table is large, because each load of the datalake then starts a Glue
job. A load every 5 minutes means 288 job starts a day for each object. With part 2, the datalake can load every 30
minutes, and the live numbers are still minutes old.

## Acceptance

| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | the seeded specs | they are loaded and saved | YAML and digests are the same as before |
| A2 | ui | the published `merchant_activity` | the engineer uses Make a live mart and ticks two values | a draft with these values, the key, `read: live`, and a line of the end of day check for each value |
| A3 | test | new transactions loaded, and `merchant_activity` not run | the live mart runs | it has the new totals, and the saved master still has the old ones |
| A4 | test | the same, and then the master runs | the end of day check runs | Same for each value. Before the master ran, the word was Behind |
| A5 | test | a refund, a changed amount and a deleted row | the live mart runs after each | the same numbers as a full run of the master at that moment |
| A6 | test | two inner models that use the same alias for different tables | the SQL is made | the same rows as when each model runs alone |
| A7 | test | each case that is refused | the mart is saved | a message that names the inner model and the reason |
| A8 | test | `run_after_load`, and a live mart with an error | an object is loaded | the load is good, the mart shows the error, and its old rows stay |
| A9 | test | the live mart on the local engine and on Spark | both run | the same rows |
| A10 | ui | the page of a live mart | the analyst opens it | "Live. Data up to" with the time, and the model that it follows |
| A11 | test | a batch loaded to staging only | the live mart runs | it has the new rows, and the datalake does not |
| A12 | test | 60 random runs with inserts, updates, deletes and old values, some batches waiting | the live rows are compared | the same as the datalake after it took the waiting batches |
| A13 | test | a batch that failed its staging tests | the live mart runs | none of its rows are used |
| A14 | test | a datalake load between two reads of a live run | the run ends | no row is counted twice, and none is left out |
| A15 | test | three waiting batches | the next normal load runs | the datalake takes all of them in order, and staging has nothing waiting. Both engines |
| A16 | test | 1 crore datalake rows and 500 waiting rows | the live mart runs in PRISM | the time is written in the test record. Goal: under 60 seconds on Spark |
| A17 | test | a published live mart, with and without waiting rows | the job config is made | only objects as inputs, the SQL inside the digest, and the capability only when waiting rows are needed |

## Tests to write first
- A1 and A3 to A9: `tests/test_live_mart.py`. A2 and A10: `web/src/pages/liveMart.test.tsx`
- A11 to A15: `tests/test_live_staging.py`
- A17: `tests/test_live_job.py`

## Standards check
- onboarding-and-models: a live mart is a model on the Models page
- datalake-scd2: the datalake still gets every row, with its history. The live rows are never written there
- specs-from-the-ui: PRISM writes the draft, and a person publishes it
- data-standards: decimals, times in UTC, `etl_business_date` on every row
- engines-and-providers: the same rows on both engines
- company-free: only synthetic data and general names

## Risks and rollback
- **Numbers that are not final.** Rows in staging passed the staging tests, and not yet the tests of the datalake. So the page
  says "Live", and only a mart can read them.
- **A slow inner model.** A live mart works out all the steps behind its columns in each run. When a run takes longer than the
  time between two runs, the page shows a warning.
- **Many small saves.** A run every 5 minutes makes 288 saves a day. A run that changes no row makes no save. In AWS the
  clean-up of old saves must be on for these tables.
- **The local engine keeps more in staging** (part 2). Batches that the datalake has are removed, as today.
- To undo: delete the live mart. No other table depends on it. A revert of part 2 needs the waiting rows loaded first.

## Not in this spec
- Everything in "Not in this intent"
- The two limits of D205 for files in the wrong order. The test above shows that they can be corrected with the last sequence
  of each key. This is a change of its own
