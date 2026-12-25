# History in base and master tables

Decisions: D214, and D216 for surrogate keys and links. Code: `prism/core/model_history.py`, `prism/core/surrogate_keys.py`,
`prism/engine/spark_versions.py`, `prism/core/modelling.py`, `web/src/components/KeepHistory.tsx` and `KeysAndLinks.tsx`.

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

## Surrogate keys and links

A **surrogate key** is one number for each row. PRISM makes it from the key columns, so the same key always gets the same number,
on each engine and in each run. A **link** puts the surrogate key of a row in another model into a column of this model. A report
can then join the two tables by one column.

1. Open the other model, for example `payment_card`. In the step **Review and publish**, tick **Surrogate key**. PRISM proposes
   the name `payment_card_sk`. Save, publish and run it.
2. Open the model that points to it, for example `card_payment`. Choose the other model in **Add a link**. PRISM proposes the
   column that has its key.
3. If the other model keeps history, choose **The version at** and a time column. The link then also names the version of that time.
4. Save and run it.

```yaml
# payment_card
surrogate_key: payment_card_sk
surrogate_key_type: number               # number | text, left out for number

# card_payment
links:
  - model: payment_card
    column: payment_card_sk              # the new column here
    on: {card_id: card}                  # key column there: column here
    as_of: paid_at                       # left out without a version
    no_match: warn                       # warn | fail, left out for warn
```

| Column | Table | What it has |
|---|---|---|
| `payment_card_sk` | both | the number of the card |
| `payment_card_sk_version` | `payment_card`, with history | the number of this version of the card |
| `payment_card_sk_version` | `card_payment`, with `as_of` | the number of the version at that time |

To see each payment with the country that the card had then:

```sql
SELECT p.payment_id, c.country
FROM base.card_payment p
JOIN master.payment_card c ON c.payment_card_sk_version = p.payment_card_sk_version
```

- **The link is worked out from the columns of this model.** So it does not matter which of the two tables is loaded first. A link
  to a version reads the versions of the other table, so that table must be there.
- **The time of a link:** a time before the first version gets the first version. A blank time gets no version. It is the same for
  a time when the other table did not have the row.
- **Another type:** the value is changed to the type of the key there. The decimal 1001.00 finds the whole number 1001, and
  1001.50 finds nothing.
- **Each run checks the links.** It says how many rows have no match, how many have no value, and how many are from before the
  first version. With `no_match: fail` a row without a match stops the run.
- **Two keys can get the same number**, though this is very rare. Each run looks for it. If it happens, nothing is written, and
  the message names both keys. Then choose the type **Text of 64 characters**. Choose text from the start for a table with
  more than 10 crore rows. Joins by text are slower.
- **The types of a key** can be whole number, decimal with up to 6 places, text and date. A decimal needs a digit before its
  places. Other types can be written in more than one way, so PRISM refuses them.
- **A text that points to a number or a date** must be written plainly, such as `1001`, `1001.00` or `2026-01-05`. With spaces,
  `1e3` or `1_000` it finds nothing.
- **A table that has rows already:** the next run gives every row its number. With history no new version starts, and old versions
  get their numbers too. Without history the run counts every row as updated.
- **When the other model changes:** if its surrogate key or its key columns get another type, its numbers change. Run it first, and
  then the models that link to it. Some tables keep rows that a run does not build, such as old versions. There the run stops, and
  asks for another name for the link.
- A model that others link to cannot be deleted, and cannot lose its surrogate key. A draft of it changes no link.
- **With "Only the changed rows"** a new version in the other table does not build old rows again. The next build of all rows does.
- In AWS, publish waits for the same LUMEN release as history. The checks of keys and links go into the job as SQL.

## Fill the past
A table that starts to keep history has only the rows of now. The datalake keeps every version of an object, so PRISM can build
the days before it.
1. Publish the model. On its page, step Review, choose **Fill history**.
2. Choose the first day. PRISM proposes the first day on which the datalake has rows of all inputs.
3. Choose each day, or only the last day of each month.
4. PRISM shows the number of builds, and about how long they take. Press **Start**.

For each day PRISM reads the objects as they were at the end of that day, and writes the versions as a run on that day does. A day
without a change in the datalake is left out. When the model uses `:business_date`, every day is built.

You can leave the page, and the runs of other models go on. This model does not run during its fill, because the last build
gives the rows of now too. The versions go into a second table first, `<model>__fill`. It takes the place of the
real table at the end, in one step. So a fill that stops or fails changes nothing.

Good to know:
- **It works only once**, in a table without old versions.
- Nothing that the table has now is lost. Rows from before the first day stay, a start that the table knows better is used, and
  `created_ts` is the earliest time that the table or the datalake knows.
- PRISM reads the datalake as it is now. A file that came late counts on its business date. So the past can be more right than
  the table of a model that ran on each day.
- PRISM uses the logic and the settings of today for all days.
- A day that does not pass the checks is left out, and the run names it. The checks of the models behind count too. If the rows
  of now do not pass, nothing is written.
- A model behind this one is worked out from its own inputs for each day. Its own table is not read or changed. On Spark this
  is done in the memory of the computer, so a very large model behind needs much memory.
- If the table of a model behind keeps keys that are gone in the source, the past does not have them. PRISM says so first.
- The versions get new numbers. If other models link to a version of this table (`as_of`), build all rows there again. PRISM
  names them.

If somebody publishes another version of the model, or of something behind it, the fill stops. Fill the past again then.

PRISM refuses, and says why, when:
- an object keeps no history in the datalake, or is not loaded on this engine
- the SQL gives another value in each run, such as `now()` or `random()`. Use `:business_date` for the date
- a link looks for a version (`as_of`) in a table that is not there yet
- the model reads every version of another model, or waiting rows
- a model behind adds rows on each run, or keeps the rows of earlier runs.

It works on your computer only. In AWS a table starts with its first run.

## In AWS
Publish the model to the domain repository as always. This needs a LUMEN release that can keep versions
(`spec_field:model_history`, 0.14.0 proposed). Until then PRISM refuses the publish, and says which release it needs.

**The models that read the table move with it.** If they went on as before, they would count the old versions too, and their
totals would be too high. So PRISM looks at each model job in the repositories of the domain:
- A job in the same repository goes into the same pull request. It gets one mark, `rows: latest`. Nothing else in it changes,
  also not its version.
- A job in another repository of the domain stops the publish. Publish that model again first.
- A job on an older LUMEN release stops the publish too. Move it to the newer release first.
- A reader whose pull request is still open stops the publish. Merge or close that pull request first.
- If PRISM cannot read a repository of the domain, it stops as well.

The jobs can be deployed in any order. A reader with the mark gets all rows until the table keeps versions, and from then on only
the latest rows, without the history columns.

**Reports and queries outside PRISM** are not in the repositories, so PRISM cannot change them. They must take only the rows
where `latest_row_indicator` is `Y`. The publish preview and the pull request say this. Tell the owners before the first run.

A table that has rows in AWS already keeps them. They become the latest versions, from the time they were last written.
The past cannot be filled in AWS yet.

## What cannot be undone
Turning history off is refused, because the old versions would be lost. For the same reason, a master with old versions
cannot become a gold master.

## Limits
- An imported job keeps only the latest rows, as it did before. Turn on history in the model if you want it.
- History starts with the first run after you turn it on. To get the days before it, see "Fill the past" above.
- If a row changes twice between two runs, the table gets only the last values. The datalake still has both.
- It needs the load pattern `merge`.
- Old versions are never removed.
- In AWS, see "In AWS" above. PRISM made and tested the job configs. No LUMEN release has run them yet.
