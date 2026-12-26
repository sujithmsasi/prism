# Spec: a table that needs history can show how a row looked on any past day, and other tables can point to it with one key

- Intent: `./intent.md`
- Status: approved 2026-12-24
- Decisions: one new decision for each part, with the next free number when it merges. Relies on D56, D58, D94, D115, D187,
  D192, D196, D209, D211

## The idea

```yaml
model: payment_card
layer: master
master_type: component                   # new: gold | transaction | component, only for a master
key: [pan_id]
history: scd2                            # scd1: only the latest row. Today only scd1 is allowed
versions:                                # new, only with scd2, and left out when nothing is changed
  starts: run                            # run | <a date or time column of the model>
  not_for: [etl_business_date]           # a change in only these columns starts no new version
  new_logic: correct                     # correct | new_version
surrogate_key: payment_card_sk           # new
```

**Which tables keep history.** Each table has its own setting. No table that exists today changes by itself.

| Table | History | When the table is new |
|---|---|---|
| Gold master | never. PRISM refuses it | off, and the tick box is not shown |
| Transaction master | yes, always | on |
| Component master | a choice for each table | off |
| Base | the standard, also for transactional data. A person can turn it off | on |
| Mart | never | off |

For a table with history, after each run PRISM compares the rows it built with the latest version of each key:

| The key | What is written |
|---|---|
| is new | a first version, marked as latest |
| has other values | the old version gets its end, and a new one starts |
| has the same values | nothing |
| is not built any more, with `delete_missing: true` | the latest version gets its end, and no new one starts |
| comes back later | a new version. The time between has no version |

The SQL of the model does not change. It gives one row for each key, as today.

## What was tested first
Done on 2026-12-24 with small scripts that are not in the repo. All data was synthetic. Spark 4.1.4 and Iceberg 1.11.0 on one
machine with 4 cores and a local disk. Read small differences in time as equal.

**What history costs.** 1 crore keys. The tables with history have 3 crore rows, three versions for each key.

| Table | Merge of 500 rows | Read all latest rows |
|---|---|---|
| No history (today) | 2.3 to 2.8 s | 2.0 to 3.0 s |
| History, not split | 5.6 to 5.9 s | 2.8 to 3.5 s |
| History, split into latest and old rows | 3.0 to 3.2 s | 2.1 to 2.6 s |

**A key as text or as a number.** 1 crore rows joined to 10 lakh latest rows.

| Key column | Size of the 1 crore rows | Join |
|---|---|---|
| Text of 64 characters, as `key_hash` today | 352 MB | 7.3 to 11.5 s |
| Number made from the same hash | 89 MB | 2.8 to 3.4 s |
| The source's own number | 31 MB | 2.8 to 2.9 s |

**Other questions**

| Question | Result |
|---|---|
| Can the past be filled later from the datalake, by building the model as on each past day? | Yes. Two joined inputs with updates, deletes and returned keys, 40 random cases: all the same as if the model had run each day |
| Does a run once a day see every change? | No. 274 of 1,332 versions were missed, because a row changed twice between two runs. The datalake still has them |
| Is the number key the same in Python, DuckDB and Spark? | Yes, for 20,000 keys |
| Do equal looking keys of other types give the same key? | `1001` as a number and as text: yes. `1001.00`, `01001`, a date with a time, and other letter case: no |
| What does the business date do to `merchant_activity`? | It is a column of the model, so a run on the next day changed all 3 of 3 rows. With history, each day would start a new version of every row |
| 300 codes over 1 crore rows in Spark, as a `CASE` or as a join | `CASE` 73 to 80 s, join 2.0 to 2.3 s |

What this says:
- **Split a table with history into latest and old rows.** PRISM does this itself. The cost of a run then stays close to
  today's.
- **Use a number as the surrogate key,** and make it from the hash. Then no table of numbers is needed, two jobs cannot give
  one key two numbers, and a full build gives the same numbers again.
- **PRISM must propose the columns that start no version.** Otherwise a table grows by all its rows each day.
- **Not tested:** S3, Glue, LUMEN, and a table with many years of versions.

## Design

### Part 1: history for the tables that need it
- **The type of a master.** The model designer asks for it: gold, transaction or component. PRISM does not guess it from the
  name. A master without a type works as today, and history cannot be turned on before the type is chosen.
- **A new base table** starts with history, in the model designer, from a request and as the 1:1 base table of an object. A person
  can turn it off. A base table that exists today keeps the setting it has.
- **Which models.** The table above, with `load.pattern: merge`. `append` and `full` are refused with the reason.
- **A change of type.** A master that is marked as transaction gets history at that time, and its present rows are kept. A
  master that has old versions cannot become a gold master, because the versions would be lost.
- **Columns.** The three history columns of D58, with their names from config, after `updated_ts`. `created_ts` stays the
  time at which the key was first written.
- **When a version starts.** At the time of the run, or at a date or time column of the model. When that date is not after
  the start of the present version, the time of the run is used, so versions never overlap and no value is lost.
- **Columns that start no version.** `not_for` takes the new values into the latest version. PRISM proposes the
  business date and each column that uses a run parameter.
- **When the logic of the model changes,** all rows can differ without a change in the source. `correct` (the standard)
  writes the new values into the latest versions and leaves the old ones as they are. `new_version` starts a version for
  each row that differs. In a run with `correct`, a real change of that same run also gets no version. The run log says so.
- **Who reads it.** `read: current` gives the latest rows and `read: history` gives all versions, as for the datalake. The
  live mart, the end of day check, "only the changed rows" and the change list use the latest rows. The model page
  shows the number of latest rows and of old versions, and **Show all versions** for one key.
- **A table that exists already.** Turning on history keeps its rows. Each becomes a latest version, which starts at its
  `updated_ts`. PRISM first shows who reads the table. Readers outside PRISM will also see old versions, so
  the person has to confirm this. Turning history off again would drop versions, so it is refused.
- **A check after each run:** one latest version for each key, and no overlap. A failed check stops the publish.
- **The 1:1 base table of an object** with `history: scd2` does not close a deleted key today. This is corrected, with a
  failing test first.

### Part 2: surrogate keys and links
- **`surrogate_key`** adds one number column, made from the key columns. It is the same for all versions of a row. A table
  with history also gets `<name>_version`, one number for each version.
- **A clash is found, not hidden.** The number has 63 bits. The chance that any two keys get the same number is about
  1 in 1,800 for 10 crore keys, and 1 in 20 for 100 crore. Each run checks this, and does not publish a table with a clash. A
  very large table can use the 64-character text instead (`surrogate_key_type: text`).
- **`links`** on another model:

```yaml
links:
- model: payment_card
  column: payment_card_sk
  on: {pan_id: pan_id}                   # key column there: column here
  as_of: transaction_ts                  # optional: the version of that time
```

- **Without `as_of`** PRISM works out the number from the columns of this model. It does not read the other table, so it does
  not matter which of the two runs first. PRISM changes the column to the type of the key first, so `1001.00` finds `1001`,
  and `1001.50` finds nothing.
- **With `as_of`** the other table must keep history, so a link to a gold master has no `as_of`. The column
  `payment_card_sk_version` names the version of that time. A date before the first version gets the first version, and the
  run says how many rows did.
- **A check on each link** counts the rows without a match. It warns, or fails when the person chooses so.
- **With "only the changed rows"** a new version there does not build old rows here again. The next full build does.
- **UI.** The model designer gets **Add a link**: choose the model, and PRISM proposes the columns.

### Part 3: fill the past from the datalake
- **Fill history** on the model page: a first day, and each day or each month. PRISM builds the model once for each step,
  with the inputs as they were at the end of that day, and writes the versions. The page shows the number of builds and a
  time estimate from the last run before it starts. At 60 seconds a build, one year is about 6 hours by day and 12 minutes
  by month.
- **Only for a table with no old versions yet,** so that nothing is written twice. A day without a change is left out.
- **What it needs:** each object behind the model keeps history in the datalake. A model as input is worked out from its own
  inputs, as in D211, with the same reasons to refuse.

### Part 4: code lists
- **A list of codes** for a domain, for example `transaction_type`: the standard value, its meaning, and the source codes
  for each source system. It is a file in `specs/<domain>/codes/`, made on a page or read from an Excel file, and approved
  as a spec.
- **In a model** a column uses the list: `codes: [{column: kind, list: transaction_type, system: aps, from_column: txn_type}]`.
  It is a setting of the model, as a link is, so mapping, SQL and steps can all use it. PRISM adds a join to the values of the
  list, never a `CASE`.
- **A code that is not in the list** gives a blank value and a warning with the codes and their counts.
- **A change in a list** is a change in the logic of each model that uses it. PRISM shows these models before it is
  published. A list can have at most 2,000 codes. A larger one is a table, and is loaded as one.

### Part 5: AWS
- **The job config** carries the history settings, the split, and the checks of keys, links and code lists as SQL. The columns
  themselves are plain SQL, so the model runner should need no change for them. This was not tried in LUMEN.
- **The merge with versions is new work for LUMEN.** Publish is refused until a release names `spec_field:model_history`.
- **All readers move together.** A published model that reads the table must read only its latest rows, or it counts old versions
  too. PRISM puts a mark, `rows: latest`, on that input in the job configs of all readers, in the same pull request (as in
  D92). LUMEN does what the mark says when the table keeps versions. A reader that cannot move stops the publish.
- **Ask to LUMEN:** the merge, the checks, the split and the mark. 0.14.0 is proposed. Filling the past in AWS is a second ask.
  Until then, history in AWS starts with the first run.

## Acceptance

| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | the seeded specs | they are loaded and saved | YAML and digests are the same as before |
| A21 | test | a gold, a transaction and a component master, a base table and a mart | history is turned on, and then off | on: refused for gold and mart, with the reason. Off: refused for the transaction master |
| A22 | ui | a new master, and a new base table | the engineer chooses each type | Keep history is hidden for gold, on and fixed for transaction, and not ticked for component. It is ticked for the base table, and can be turned off |
| A2 | test | a model with history, on the local engine and on Spark | a new, a changed, a same, a gone and a returned key are run | the table in "The idea", and the same rows on both engines |
| A3 | test | the same data | the model runs again | no row is written |
| A4 | test | a change in the business date only | the model runs | no new version |
| A5 | test | a version date that is earlier than the present version | the model runs | no overlap, and both values are kept |
| A6 | test | changed SQL, with `correct` and with `new_version` | the model runs | no new version, and one for each row that differs |
| A7 | test | models, a live mart and the end of day check that read the table | they run | the same numbers as before history was turned on |
| A8 | test | "only the changed rows" and all rows | 20 random rounds | the same versions |
| A9 | ui | a table that exists already | the engineer turns on history | the readers are shown and confirmed, and no row is lost |
| A10 | test | a deleted key in a 1:1 base table with history | the object is loaded | its latest version gets an end |
| A11 | test | 1 crore keys with three versions each, 500 changes | the merge runs on Spark | the time is in the test record. Goal: less than twice the time of a table without history |
| A12 | test | a surrogate key of one and of two columns, with blanks | both engines and Python make it | the same number |
| A13 | test | two keys that are made to clash | the model runs | the run fails, names both keys, and the table stays as it was |
| A14 | test | a link from a decimal, a text and a date column | the model runs | each finds its row. A row without a match is counted |
| A15 | ui | transactions before and after a card changed | the engineer adds a link with `as_of` and runs | old transactions show the old country, and new ones the new country |
| A16 | test | 40 random histories with two inputs | the past is filled by day | the same versions as a run on each day |
| A17 | ui | the published `payment_card` with no old versions | the engineer chooses Fill history | the number of builds and the time are shown first, and then the versions |
| A18 | ui | a code list with an unknown code in the data | the model runs | the meaning for known codes, and a warning that names the unknown one |
| A19 | test | 300 codes | the SQL is made | a join, and no `CASE` |
| A20 | test | a published table that gets history, with two readers | the pull request is made | it has the job configs of both readers, and is refused when the release cannot keep history |

## Tests to write first
- A1 to A8, A10 and A21: `tests/test_model_history.py`. A9 and A22: `web/src/pages/modelHistory.test.tsx`
- A12 to A14: `tests/test_model_links.py`. A15: `web/src/pages/modelLinks.test.tsx`
- A16: `tests/test_fill_history.py`. A17: `web/src/pages/modelHistory.test.tsx`
- A18 and A19: `tests/test_code_lists.py`, `web/src/pages/codeLists.test.tsx`
- A20: `tests/test_history_job.py`
- A11 is a measured run, written in the test record

## Standards check
- datalake-scd2: the same three columns, the same names from config, the same meaning
- onboarding-and-models: history is a setting of a base or master model. Onboarding still ends at the datalake
- specs-from-the-ui: each setting, link and code list is made on a page, and a person publishes it
- engines-and-providers: the same rows on both engines, and one spec
- data-standards: times in UTC, snake_case names
- company-free: only synthetic data and general names

## Risks and rollback
- **Readers outside PRISM** see old versions when a table gets history, and can count a key more than once. PRISM knows only
  the readers in the domain. So for a table that many read, a new table with history beside it is safer, and the page says
  so.
- **Old personal data stays longer.** A changed address stays in the old version. OQ3 asks for how long.
- **History starts late.** Without part 3, the first version of each row starts with the first run.
- **The table grows** with each change. The rows are counted on the model page.
- To undo part 1: no version may be lost, so a revert first copies the latest rows to a table without history.

## Not in this spec
- Everything in "Not in this intent"
- Each change between two runs. A model sees the rows at the time of its run, and the datalake has the rest
- An object whose datalake changes from `append` to `scd2` gets its deleted keys back on the local engine. This is an old
  fault with a change of its own
