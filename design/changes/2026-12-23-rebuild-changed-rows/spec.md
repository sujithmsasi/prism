# Spec: a model builds only the rows that changed

- Intent: `./intent.md` (draft)
- Status: draft
- Decisions: adds one (next free number at the build); changes the `read: changes` part of D94; relies on D94, D115,
  D155, D156, D187
- Timings behind the choices: `./timings.md`

## Design

### 1. How a run works

1. **See what changed.** For each input, the run takes the place in the change list where the last run stopped
   ("Reading it" in `docs/change-list.md`).
2. **Find the touched output rows.** Each input says which output rows its changes touch. The run looks at the changed
   input rows as they are now and as they were before, so a phone that moves from one customer to another touches both.
3. **Build those rows only.** The model's own SQL runs over inputs filtered to the touched keys, and its result is
   filtered to the same keys.
4. **Check, then merge.** The tests run on the built rows. Then one merge adds, changes and, where the load says so,
   removes rows.
5. **Save the place.** The new place of each input is saved in the same Iceberg save as the rows
   (snapshot property `prism.inputs`). So rows and place move together, and a run that fails is simply done again.
   LUMEN also copies it to the central control tables, for people and other tools to see.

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
  whose changes should wait for the next full build; PRISM shows this as a warning on the model.
- **`read: changes`** stays valid in old specs and reads current rows, as today. The job importer writes
  `rebuild: changed` instead.

### 3. When a run builds all rows

The run says which of these was the reason:
- the first run, or no saved place
- a row of type `A` in the change list, or any other case where the list cannot be trusted
- the model's spec, or the spec of an input, has a new version
- the model uses a parameter, such as `business_date`, and its value is not the same as in the last run
- an input without `touches` changed, or has no change list and its table changed
- more than 20% of the rows are touched (`models.changed_rows_limit` in config)
- the last full build is older than `full_every`

### 4. The safety check

A wrong `touches` would leave old values in the table, so nobody should have to trust it:
- **Check changed rows** on the model page changes some sample rows of each input, builds both ways and compares the
  tables. It names the input and the rows that differ.
- A model with `rebuild: changed` cannot be published until this check has passed for that version.
- `full_every` compares too: the run says how many rows the full build corrected. Any number above zero is a warning.

### 5. Writing with a merge on Spark

Today PRISM on Spark brings a model's whole result into Python and writes the whole table again, also for
`pattern: merge`. This changes first, for every model with a load block:
- The result stays in Spark, and one `MERGE` writes it. Rows with the same record hash are not touched.
- Up to 1,000 keys are written into the merge condition. For more, their lowest and highest key.
- When the model's key has a column that grows with time, such as an id, its lowest and highest value go in as well.
- The write method stays merge-on-read, and no bucket key is added. The model page can set `table.sort_by`, for tables
  where people often filter on one column.

### 6. Models that read models

A model table with `rebuild: changed` keeps its own change list, as an object does, in `<layer>.<model>_changes`. So a
master can follow a base table, and a mart a master.

### 7. Screens, API and publish

- Model designer: **Rebuild** (all rows, only the changed rows) and **Build all rows again every** in the load form;
  on each input, **A change here touches**, filled in by PRISM.
- Runs: "500 of 1,00,00,000 rows built: 300 from customer, 100 from address, 100 from phone", or the reason for a full
  build. **Build all rows now** is a choice on Run.
- API: the run record has these numbers; `POST /api/models/{domain}/{model}/check-changed` runs the check.
- Publish: the job config names the capability `load_rebuild:changed`, and publish is refused until the job's LUMEN has
  it. The compiled block carries the `touches` SQL, so LUMEN runs the same query.
- Local engine: the same rules and the same result. It still writes the whole table, which is small.

## Acceptance

| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | a model without the setting | it is saved and run | YAML, digest and rows are as before |
| A2 | test | a merge model on Spark, some rows changed | it runs | one `MERGE` is saved, unchanged rows keep their `updated_ts`, and the rows equal the local engine's |
| A3 | test | `card_transaction` with `rebuild: changed`; one card and two transactions change | it runs, on both engines | only the touched transactions are built, and the table equals a full build |
| A4 | test | a child row that moves from one parent to another | the model runs | both parents are built again |
| A5 | test | an input row that is gone | the model runs with `delete_missing` on, and off | the output row goes, or stays, as in a full build |
| A6 | test | a run that fails in the merge | it runs again | no change is lost, and none is counted twice |
| A7 | test | each case in section 3 | the model runs | it builds all rows, and the run says why |
| A8 | test | 200 random rounds of changes over all inputs of the three seeded models | each round runs both ways | the tables are equal every time |
| A9 | test | a model with a wrong `touches` | Check changed rows runs | it fails and names the input; publish is refused |
| A10 | test | a master that reads a base model | a source row changes and both run | the master builds only the touched rows |
| A11 | ui | `card_transaction` in the model designer | Rebuild is set, the check run, and a changed file loaded | the page shows what was built and why |
| A12 | test | the model of A3 | it is published to a job on LUMEN 0.4.0 | publish is refused and names what is needed |
| A13 | test | a table of 10 lakh rows, 500 changes, on Spark | it runs both ways | the changed-rows run takes less than half the time |

## Tests to write first
- A2: `tests/test_model_merge.py`; A1, A3 to A10, A12: `tests/test_rebuild_changed.py`; Spark cases marked `spark`
- A11: Vitest for the load form, the inputs and the Runs text; A13: a script, not part of `make verify`

## Standards check
- engines-and-providers: one spec for both engines, and tests compare their rows
- specs-from-the-ui: every new field has a control, and PRISM fills in `touches`
- deploy-through-iris: publish only opens a pull request; LUMEN does the work in AWS
- plain-language: the run explains itself in one sentence

## Risks and rollback
- **A change that is missed.** Guarded by the check before publish, the regular full build, and "when not sure, build
  all rows". Setting `rebuild: all` goes back at once.
- **Models that rank or total across all rows** (a rank over the whole table, a share of the total). A change touches
  every row, so the check fails and the model stays on `all`.
- **Many small delete files.** Merges need a clean-up about once a day (`timings.md`). In AWS the Glue table optimiser
  or a LUMEN job does it. PRISM shows a warning when a table has more than 100 delete files.

## Not in this spec
- Iceberg format 3 for a table; history (SCD2) in model tables; the end of day check; reading straight from staging.
