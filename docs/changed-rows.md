# Models that build only the changed rows

A model joins several tables. When 500 rows of them change, a run does not have to build all its rows again. With
`load.rebuild: changed`, a run finds the keys of the model that those 500 rows touch, builds only these rows, and merges
them into the table (D192). The result is the same table as a full build gives.

## Turning it on
In the model designer, on **Review and publish**, set **Rebuild** to **Only the changed rows**. PRISM reads the model's
SQL and fills in what a change in each input touches. Then save, and run **Check changed rows**.

```yaml
inputs:
- ref: customer
  alias: customer
  touches: {customer_id: customer_id}      # key column of the model: column of this input
- ref: address
  alias: address
  touches: SELECT customer.customer_id FROM customer JOIN address ON customer.address_id = address.address_id
- ref: country
  alias: country
  on_change: ignore                        # wait for the next build of all rows
load:
  pattern: merge
  delete_missing: true
  rebuild: changed
  full_every: 7 days
```

- **`touches`** gives key columns of the model. It can give only some of them. As a map, it says which column of the input
  has the same value. As a SELECT, the input's own alias stands for its changed rows, and every other alias for all rows.
- An input without `touches` builds all rows when it changes.
- Two `touches` may not read each other's input. Take the key `card_scheme || currency`, made from a card and its
  transaction. When both change in one run, the old key needs both old rows, and each query sees only one of them. PRISM
  then fills in `touches` for one of the two, and a change in the other builds all rows.
- Each input needs its change list (`docs/change-list.md`). Without it, a change there builds all rows. An object keeps
  one when its spec asks for it. A model keeps one when it builds only its changed rows itself.

## What a run does
1. It takes the latest save of each input, and reads from each change list the keys that came after the last run.
2. It reads **every version** of those rows, also the closed ones. So a row that moved from one parent to another touches
   both.
3. It runs `touches` on these rows, and gets sets of touched keys. Inputs that give the same key columns share a set.
4. It filters each input to the touched keys, where the SQL shows that a column always equals a key column. Other
   inputs are read in full. This is slower, and never wrong.
5. It runs the model's SQL, and keeps the rows whose key was touched.
6. It tests these rows, compares them with the old rows of the same keys, and merges the difference. With
   `delete_missing`, only a touched key can go.
7. The places in the change lists are written in the **same save** as the rows, as the table property `prism.inputs` of that
   snapshot. So a run that fails is simply done again, and no change is lost or skipped. When no row changed, a save without
   rows moves the places on.

## A model that reads a model
A master can follow a base model, and a mart a master (D196). Set **Rebuild** to **Only the changed rows** on each of
them. A model with this setting keeps a change list of its own table, `<layer>.<model>_changes`:

- It is the same small table as for an object (`docs/change-list.md`): the key, new, changed or gone, and the run.
  `batch_id` is the id of the run. `changed_columns` is blank: to fill it, the run would have to read the old rows once
  more, and no reader needs it.
- A build of all rows also lists only the rows that are really different. So a master still builds a few rows after its
  base model built all of them.
- One row of type `A` is written instead when the table is new, has other columns than before, or had no list until now.
- A run that changes no row adds nothing to the list. Its save carries the same place in the list as the one before.

A model's table keeps no closed rows. So "every version" in step 2 above is found in another way: the listed rows as they
were at the save that the last run read, and as they are at the save of this run. Two rules follow from this:

- A run reads a model input **as of the save that it notes as its place**, and not as it is a moment later. Else a row
  that changes in between was used by the rows built, and nobody could find its old value again.
- The old save must still be there. When a clean-up of old snapshots removed it, the next run builds all rows. So keep
  the snapshots of a model's table longer than the time between two runs of the models that read it.

Run the models in order, base first. A workflow does this. When the base model ran three times since the master did, the
master reads all three lists at once.

## When all rows are built
A run builds all rows, and says why, when:
- the check has not passed for this version of the model and its inputs
- the table has no saved place, or the place is of another version of the model, an input or a parameter
- an input changed that has no `touches` or no change list, or that was read from another engine or from sample rows
- a change list says that everything may have changed, or does not go back to the last run
- an input's table was made again or put back to an earlier time, or the save that the last run read is gone
- more than `models.changed_rows_limit` (0.1) of the rows are touched, and more than 1,000: a full build is then as quick
- the last full build is older than `full_every`
- a person chose **Build all rows now**

After a full build of the last three kinds, the run also counts the rows that were wrong: rows with other values that no
waiting change explains. The number should be 0. Anything else means that `touches` misses something, or that somebody
edited the table. The count is left out when an ignored input changed, because its rows are old on purpose.

## What PRISM refuses
PRISM follows each use of an input through the joins, groups and ranks to the model's key. It refuses the setting when
one change can touch every row:
- a rank or a running total over rows of different keys, such as `RANK() OVER (ORDER BY amount)`
- a total over another group than the key, joined back to the rows
- `CURRENT_DATE`, `now()`, `age(created_at)` or `random()`: the same row then gives another value each day or each time. Use `:business_date`

It also refuses two `touches` that read each other's input.

PRISM proposes nothing, and the input builds all rows, when it cannot follow the SQL, and also when a key column comes
from the side of an outer join that can be blank: a row there moves to the blank key and back when its match comes or goes.

## The check
**Check changed rows** takes up to 150 rows of each input and changes them in memory: new values, another parent, new rows,
rows that are gone. After each change it builds the model both ways and compares the tables. It does this for each input,
then for all together. When it fails, it names the input and some rows. The result holds for this text of the model and its
inputs. After an edit, runs build all rows until the check passes again.

The check cannot prove that a `touches` is right: it tries random changes on a few rows. That is why all rows are built
again every few days.

## Publishing
The job config names the capability `load_rebuild:changed`. Publish waits until the LUMEN release of the job has it
(planned for 0.10.0, after the change list in 0.9.0; `runtime.rebuild_changed_since` in `config.yaml` overrides it), and
until the check has passed.

`compiled.changed_rows` has what LUMEN needs, in Spark SQL and inside the digest of the `compiled` block:

| Field | What it is |
|---|---|
| `key`, `full_every`, `limit`, `few_rows` | as above |
| `change_list` | the change list of this model's own table, which the run writes just before the table's save |
| `params` | parameters that can change the rows: another value means a full build |
| `sets` | name -> `inputs` that fill it, its key `columns`, and `rows`: the condition an output row `i` meets when its key is in the set |
| `inputs[].on_change` | `touched`, `all` or `ignore` |
| `inputs[].touches` | the query of step 3. The alias stands for all versions of the changed rows, **before** the input's `filter`: a row that the filter leaves out now can have been in the model before. Every other alias stands for its rows after its `filter` |
| `inputs[].filters` | for each set, the condition on an input row `i`. `null` means that the input is read in full while this set has keys |

An input is filtered with the conditions of all sets that have keys, joined with `OR`. The conditions read a set by its
name.

For an input that is a model, "all versions" are its listed rows as of two saves of its table: the one in the last place,
and the one of this run. On Spark 4.1 with Iceberg 1.11, read a save with the option `versionAsOf`; `snapshot-id` is refused.

An input with `read: changes` cannot be published. A total over only the changed rows would replace the right total. Use
this setting instead.

## Not built yet
- The numbers of runs in AWS. PRISM shows them for its own runs; LUMEN has to report the others.
