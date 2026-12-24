# Live marts

Decision: D211. Code: `prism/core/live_model.py`, `prism/core/model_spec.py`, `web/src/components/LiveMart.tsx`.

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

In a mart that you write yourself, choose **Live, from the loaded rows** on an input that is a model.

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
| Both have the newest rows, and a value differs | Different |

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

## Limits

- The numbers are as new as the datalake. Rows that wait in staging are not read yet.
- The numbers can still change during the day. The followed model stays the final one.
- A run checks its own tests, and that no model behind it repeats a key. It does not run the other tests and rules of those
  models.
- A followed model can build only its changed rows, and leave out changes of one input. The live mart has those changes at
  once, so the check says Different until the next full build.
- Verify shows the numbers for today. A run is for the newest date that was loaded.
- When the SQL of a followed model gives no rows, that model can keep its old rows. The live mart then has none.
- Publish to a domain repository is refused for now. PRISM does not write the job of a live mart for AWS yet.
- The live mart works out every step behind its columns in each run. Follow a simpler model when that takes too long.
