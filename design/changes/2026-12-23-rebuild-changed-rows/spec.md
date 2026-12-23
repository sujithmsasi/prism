# Spec: a model builds only the rows that changed

- Intent: `./intent.md` (approved 2026-12-23)
- Status: approved 2026-12-23
- Decisions: D191 (part 1), then one for each later part. They change the `read: changes` and saved
  positions parts of D94 and D187, and "the table rewritten" in D115. They rely on D18, D155 and D156
- Timings behind the choices: `./timings.md`

## Design

### 1. How a run works

1. **See what changed.** For each input, the run takes the place in the change list where the last run stopped
   ("Reading it" in `docs/change-list.md`).
2. **Find the touched output rows.** Each input says which output rows its changes touch. The run looks at every
   changed input key as it is now and as it was before, whatever its change type. So a phone that moves from one
   customer to another touches both.
3. **Build those rows only.** The model's own SQL runs, and its result is filtered to the touched keys. Where it is
   safe, the inputs are filtered first (section 3), which saves most of the time.
4. **Check, then merge.** The tests run on the built rows. Then one merge adds and changes rows. With
   `delete_missing` on, a touched key that has no row any more is removed. Keys that were not touched are never removed.
5. **Save the place.** It is saved in the same Iceberg save as the rows (snapshot property `prism.inputs`), with the
   parameter values, the spec versions and the time of the last full build. So rows and place move together, and a run
   that fails is simply done again. A run that finds nothing to write still saves the place, in a save without rows.

Keys with a blank part are allowed (D18), so every match uses `key_hash` or a comparison that treats two blanks as
equal. `when_no_rows` applies to full builds only: no touched rows is normal, and the run says "Nothing changed".

### 2. Spec fields

```yaml
inputs:
- ref: customer
  alias: cust
  touches: {customer_id: customer_id}     # model key column: column of this input
- ref: phone
  alias: ph
  touches: {customer_id: customer_id}
- ref: currency
  alias: cur                              # no touches: a change here builds all rows
load:
  pattern: merge
  rebuild: changed                        # all (default, not written) | changed
  full_every: 7 days                      # build all rows again after this long; default 7 days
```

- **`touches`** is a list of columns, or one short `SELECT` when the way to the key goes through another input. In the
  seeded `card_transaction`, a changed card touches its transactions:
  `SELECT txn.transaction_id FROM txn JOIN pan ON pan.pan_id = txn.pan_id`, where `pan` holds only the changed cards.
- **PRISM fills it in.** For a mapping model PRISM works it out from the joins. For SQL and steps models PRISM
  proposes it from the SQL where it can, and a person confirms it.
- **An input without `touches`** builds all rows when it changes. A person can set `on_change: ignore` for an input
  whose changes should wait for the next full build. The model page shows a warning, and each run names the ignored
  inputs that changed.
- **`rebuild: changed` needs `pattern: merge`.** Other patterns are refused. With `change_detection: none`, every
  touched row is written, also when it is the same as before.
- **A model without a load block** drops gone rows today, because the whole table is replaced. So when a person sets
  Rebuild there, PRISM writes `pattern: merge` with `delete_missing: true`, and says so.
- **`read: changes`** in old specs reads current rows in PRISM, as today. Publish refuses it and offers Rebuild
  instead: a total over only the changed rows would write part totals over the right ones. The job importer writes
  `rebuild: changed`.

### 3. When only a part is safe to build

PRISM reads the model's SQL and decides. The model page shows the answer for each input.

| In the SQL | What PRISM does |
|---|---|
| The input's key column goes unchanged through every join, total and window | filters this input first (quick) |
| It does not, or PRISM cannot tell: rows of old versions, an input used in two roles, a chain of inputs | reads this input in full and filters the result (right, but slower) |
| A rank or total across rows of different output keys | refuses `rebuild: changed`: one change touches every row |
| The clock or a random value (`CURRENT_DATE`, `now()`, `random()`) | refuses it, and proposes `:business_date` |

Two `touches` may not read each other's input. When both inputs change in one run, neither would find a key made from
both old rows. PRISM then fills in one of them, and a change in the other input builds all rows.

PRISM writes the filters and the `touches` SQL into the compiled block. LUMEN runs them and works out nothing itself
(D155).

### 4. When a run builds all rows

The run says which of these was the reason:
- the first run, or no saved place
- a row of type `A` in the change list, or any other case where the list cannot be trusted
- the model's spec, or the spec of an input, has a new version
- the model uses a parameter, such as `business_date`, and its value is not the same as in the last run. So such a
  model builds all rows once a day, and only the changed rows in the other runs of that day
- an input without `touches` changed, or an input has no change list and its table changed
- an input was read from its sample, or from the other engine's table
- more than 10% of the rows are touched (`models.changed_rows_limit` in config), and more than 1,000 rows
- the last full build is older than `full_every`

The change list is off by default. The designer names each input that has none and offers to turn it on.

### 5. The safety check

A wrong `touches` would leave old values in the table, so nobody should have to trust it:
- **Check changed rows** on the model page changes some sample rows of each input, moves some to another parent and
  removes some. It builds both ways and compares the tables, and names the input and the rows that differ. Ignored
  inputs are left out.
- The pass belongs to the exact text of the model's spec and its inputs' specs. When one of them changes, runs build
  all rows until the check passes again. Publish needs a pass.
- A full build after `full_every` compares too. The run says how many rows were wrong although no waiting change and
  no ignored input explains them. Any number above zero is a warning.

### 6. Writing with a merge on Spark

Today PRISM on Spark brings a model's whole result into Python and writes the whole table again, also for
`pattern: merge`. This changes first:
- `pattern: merge` is written with one `MERGE`, and rows with the same record hash are not touched. `append` only adds
  rows. `full`, and models without a load block, replace the table as before. The table is also replaced when the
  model's columns changed.
- Inputs and result stay in Spark. The result goes to a work table, and tests and step counts run there as queries.
  Join warnings are shown in Verify, as today; a run does not record them.
- `key_hash` and `record_hash` made in Spark must equal the ones PRISM's Python code writes today. If not, the first
  merge into an existing table would add every row again.
- Up to 1,000 keys go into the merge condition, in lists of at most 200, because Iceberg does not skip files for a
  longer list. Timed in part 1: 3 to 4 s with 1,000 keys in the condition, 7 s for 5,000 rows without them.
- When the model's key has a number or date that is never blank, its lowest and highest value go in as well. This
  helps only when mostly new ids change.
- The write method stays merge-on-read, and no bucket key is added.

### 7. Models that read models

A model table with `rebuild: changed` keeps its own change list, as an object does, in `<layer>.<model>_changes`. So a
master can follow a base table, and a mart a master. A full build writes the real differences to the list, and writes
`A` only when the table is new, its columns changed, or it had no list yet.

A model's table has no closed rows. So the old values of a changed row are read from the table as it was at the save that
the last run read. A run reads a model input as of the save that it notes as its place. The list does not name the changed columns, because
that costs one more read of the old rows (D196).

### 8. Screens, API and publish

- Model designer, load form: **Rebuild** (all rows, only the changed rows) and **Build all rows again every**.
- Model designer, each input: **A change here touches** (filled in by PRISM), and **When this input changes** (build
  the touched rows, build all rows, wait for the next full build).
- Runs: "500 of 1,00,00,000 rows built: 300 from customer, 100 from address, 100 from phone", or the reason for a full
  build. **Build all rows now** is a choice on Run.
- API: the run record has these numbers; `POST /api/domains/{domain}/models/{model}/check-changed` runs the check.
- Publish: the job config names the capability `load_rebuild:changed`, and publish is refused until the job's LUMEN has
  it. Without the setting, the job config and the YAML have none of the new fields.
- Local engine: the same rules and the same result. It still writes the whole table, which is small.
- PRISM does not read run results back from LUMEN, except run status. So the warnings of this spec show in PRISM for
  local runs only. For runs in AWS, LUMEN must report them (see the asks in `plan.md`).

## Acceptance

| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | a merge model on Spark, some rows changed, in a table that today's code wrote | it runs | one `MERGE` is saved, unchanged rows keep their `updated_ts`, no key is there twice, and the rows equal the local engine's |
| A2 | test | an `append` model, a `full` model and one without a load block | they run on Spark | they load as before |
| A3 | test | a model without the new setting | it is saved, run and published | YAML, job config, digest and rows are as before |
| A4 | test | `card_transaction` with `rebuild: changed` and change lists on; one card and two transactions change | it runs, on both engines | only the touched transactions are built, and the table equals a full build |
| A5 | test | a child row that moves from one parent to another, in an SCD2 and in an append-only input | the model runs | both parents are built again |
| A6 | test | an input row that is gone, also when it is the only change | the model runs with `delete_missing` on, and off | the output row goes, or stays, as in a full build; no other row goes |
| A7 | test | `settlement_entry`, with fee rows that have a blank key part | a fee row changes | it is updated, and no key is there twice |
| A8 | test | a run that fails in the merge | it runs again | no change is lost, and none is counted twice |
| A9 | test | each case in section 4 | the model runs | it builds all rows, and the run says why |
| A10 | test | models with old versions, an input used twice, a rank over the table and `CURRENT_DATE` | Rebuild is set | PRISM filters, reads in full or refuses as in section 3 |
| A11 | test | 200 random rounds of changes over all inputs of the three seeded models and the first two of A10 | each round runs both ways | the tables are equal every time |
| A12 | test | a model with a wrong `touches` | Check changed rows runs | it fails and names the input; runs build all rows; publish is refused |
| A13 | test | a model that passed the check | the spec of an input changes | runs build all rows until the check passes again |
| A14 | test | the model of A4, and a model with `read: changes` | each is published to a job on LUMEN 0.4.0 | publish is refused and names what is needed |
| A15 | test | a table of 10 lakh rows, 500 changes, on Spark | it runs both ways | the changed-rows run takes less than half the time |
| A16 | ui | `card_transaction` in the model designer | Rebuild and the input choices are set, saved and opened again | the values are kept, and the page offers to turn on the missing change lists |
| A17 | ui | the model of A16, checked | a changed file is loaded, the model is run, then **Build all rows now** | Runs shows what was built and why, both times |
| A18 | test | a master that reads a base model | a source row changes and both run | the master builds only the touched rows |

## Tests to write first
- A1, A2: `tests/test_model_merge.py`; A3 to A14, A18: `tests/test_rebuild_changed.py`; Spark cases marked `spark`
- A16, A17: Vitest for the load form, the inputs and the Runs text; A15: a script, not part of `make verify`

## Standards check
- engines-and-providers: one spec for both engines, and tests compare their rows
- specs-from-the-ui: every new field has a control, and PRISM fills in `touches`
- deploy-through-iris: publish only opens a pull request; LUMEN does the work in AWS
- plain-language: the run explains itself in one sentence

## Risks and rollback
- **A change that is missed.** Guarded by section 3, the check, the regular full build, and "when not sure, build all
  rows". Setting `rebuild: all` goes back at once.
- **A `touches` that a person writes by hand can be wrong**, and sample rows may not show it. The full build after
  `full_every` finds it and says so.
- **Many small delete files.** Merges need a clean-up about once a day (`timings.md`). In AWS the Glue table optimiser
  or a LUMEN job does it.

## Not in this spec
- Iceberg format 3 for a table; history (SCD2) in model tables; the end of day check; reading straight from staging.
