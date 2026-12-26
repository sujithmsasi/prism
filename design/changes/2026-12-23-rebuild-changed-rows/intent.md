# Intent: a model builds only the rows that changed

- Date: 2026-12-23
- Owner: data platform lead
- Status: approved 2026-12-23
- Ticket: none

## Problem
A model reads all its input rows, works out all its output rows and writes the whole table, also when 500 rows out of
one crore changed. So a refresh every 30 minutes costs as much each time as the one daily run. The change list (D187)
now says which keys each load changed, but no model reads it.

## Outcome
A person can set a model to build only the changed rows. The table then has the same rows as after a full build, and a
run costs about as much as the number of changes.

## Result checked on one real case
The seeded `card_transaction` model. One card and two transactions change. The next run builds only the transactions
these changes touch, the run says how many and why, and a full build gives the same table.

## Constraints
- D94 (loads, publish after checks, no processed flags), D115 and D156 (steps and stages), D155 (LUMEN runs the
  compiled SQL), D187 (change list), engines-and-providers, specs-from-the-ui
- A model without the setting builds as before, and its YAML and digest stay the same
- When PRISM is not sure which rows a change touches, it builds all rows. It never leaves a wrong row in silence

## Not in this intent
- As an engineer, I can choose Iceberg format version 3 for a table, with a warning about the tools that cannot read
  it (own small change, see `plan.md`).
- As an analyst, I can see that the day's figures are checked and final (the end of day check).
- As an engineer, I can keep history (SCD2) in a base table.

## Open questions
- OQ1 Which LUMEN release builds only the changed rows? -> runtime (LUMEN) owner, before part 2 is
  merged. 0.9.0 is agreed for the change list; publishing such a model waits for the answer.
