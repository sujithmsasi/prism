# Intent: PRISM ships each model's Spark SQL to LUMEN

- Date: 2026-12-17
- Owner: data engineer in a domain team
- Status: approved 2026-12-17 (the split of work: PRISM compiles, LUMEN runs)
- Ticket: none

## Problem
A published model's job config names only its spec. To run it on Glue, LUMEN would need its own step compiler and
SQL converter, a second compiler that could build a different table from the same spec. The Glue template gives a
scheduler no way to change a parameter per run, and the LUMEN release numbers in PRISM's notes no longer match
LUMEN's release order.

## Outcome
A model job config carries the Spark SQL PRISM's Verify runs, with a digest; each parameter with a default is a
Glue job argument; publish notes name the LUMEN releases that will really run each feature.

## Result checked on one real case
The seeded six-step model `merchant_activity` published to a domain repository: its job config has the compiled
block, and that SQL, run in plain Spark with named arguments over the sample inputs, gives the same row count as
PRISM's local build.

## Constraints
- D66, D94, D103, D115, D129; tests-and-verify; company-free; plain-language for preview notes.

## Not in this intent
- Athena step SQL (waits for LUMEN to run Athena phases); reading LUMEN's release manifest (D90).

## Open questions
- Where the model spec's contract name lives: built in the job config (`spec.contract`), the person may prefer the
  spec file.
