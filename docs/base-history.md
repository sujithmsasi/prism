# History in base and master tables

Decision: D214. Code: `prism/core/model_history.py`, `prism/engine/spark_versions.py`, `prism/core/modelling.py`,
`web/src/components/KeepHistory.tsx`.

A table can keep the old versions of a row. Then you can see how a row looked on any day since history was turned on.

## Which tables keep it

| Table | Old versions |
|---|---|
| Gold master | never |
| Transaction master | always |
| Component master | you choose, off at first |
| Base | on at first, also for transactional data. You can turn it off |
| Mart | never |

No table that you have today changes by itself. A master without a type keeps only the latest rows, as before.

## Turn it on

1. Open the model. For a master, choose the **Type of master** in the step **Target**.
2. In the step **Review and publish**, tick **Keep history**. For a transaction master it is on, and you cannot turn
   it off. For a new base table it is on, and you can turn it off.
3. Some columns change on each run, such as the business date. In a new table PRISM leaves them out by itself. In an older
   table, choose **Leave them out**. PRISM also names columns that the date only has a part in, such as the age of a payment.
   There you decide.
4. Save. If the table has rows already, PRISM shows who reads it. Choose **Keep history and save**.

```yaml
model: payment_events
layer: master
master_type: transaction                 # gold | transaction | component
key: [payment_id]
history: scd2
versions:                                # left out when nothing is changed
  starts: changed_on                     # run, or a date or time column of the model
  not_for: [etl_business_date]           # a change in only these columns starts no version
  new_logic: correct                     # correct | new_version
load: {pattern: merge, delete_missing: true}
```

## What a run writes

| The key | What is written |
|---|---|
| is new | a first version, marked as latest |
| has other values | the old version gets its end, and a new one starts |
| has the same values | nothing |
| has other values only in `not_for` columns | the new values go into the latest version |
| is not built any more, with `delete_missing: true` | the latest version gets its end |
| comes back later | a new version. The time between has no version |

- The three history columns are `record_effective_date`, `record_expiration_date` and `latest_row_indicator`. Settings >
  Standards can give them other names.
- `created_ts` stays the time when the key was first written.
- **The start of a version** is the time of the run, or your date column. PRISM uses the time of the run when that date is
  blank, in the future, or not after the start of the version before it. So versions of a key never overlap.
- **In each run** PRISM checks that a key has one latest version, and that no version ends before it starts. If this is wrong,
  nothing is written. On Spark it checks the keys that the run writes.

## When the logic of the model changes

A change in the SQL can change every row, though nothing changed in the source.

- **Correct the latest versions** is the standard. The latest versions get the new values, and old versions keep theirs. If a row
  also changed in the source since the last run, that change gets no version. The run says so.
- **Start a new version of each row that differs** keeps the earlier result too.

If a column changes its type and an old value does not fit, the run stops and nothing is written. Give the column a new name.

## Who reads the table

- Models, live marts, the end of day check and lineage get **only the latest rows**, with the same columns as before.
- A model gets every version with **Every version, old ones too** on its input (`read: history`).
- On the model page, **Show all versions of** gives the versions of one of the rows shown there. For another row, use the query
  page.
- **Reports and tools outside PRISM see the old versions too.** They must read only the rows with `latest_row_indicator = 'Y'`.
- The **Query** page and its saved queries also see the table as it is. A table with old versions has the word *history* beside
  it. The first query for a model already leaves the old versions out.

## What cannot be undone
Turning history off is refused, because the old versions would be lost. For the same reason, a master with old versions
cannot become a gold master.

## Limits
- An imported job keeps only the latest rows, as it did before. Turn on history in the model if you want it.
- History starts with the first run after you turn it on. The days before it are not filled.
- If a row changes twice between two runs, the table gets only the last values. The datalake still has both.
- It needs the load pattern `merge`.
- Old versions are never removed.
- In AWS, publish waits for a LUMEN release that can keep versions (`spec_field:model_history`, 0.14.0 proposed).
