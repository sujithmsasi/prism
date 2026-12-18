# Intent: a new sqlglot release cannot quietly change the SQL LUMEN runs

- Date: 2026-12-18
- Owner: product owner for PRISM
- Status: approved 2026-12-18
- Ticket: none

## Problem
PRISM accepts any sqlglot from 25 up. sqlglot turns the DuckDB SQL people write into the Spark SQL that goes to
LUMEN in each model's job config (D66, D155), and it formats model SQL for reading (D54). sqlglot ships several
releases a month, and 30.40.0 (2026-12-10) has a breaking optimizer change. A fresh install could pick up a new
release and change the shipped Spark SQL without any test noticing.

## Outcome
sqlglot is pinned to one release line. The Spark SQL of every seeded model, and of the DuckDB constructs models
use, is kept in files; a test fails when a sqlglot release changes any of it, and says how to move the pin.

## Result checked on one real case
With sqlglot 25.34.0 installed, the tests fail on `merchant_activity` and on the DuckDB cases; with 30.39.0 and
30.41.0 they pass.

## Constraints
- tests-and-verify, decisions-log, engines-and-providers, company-free. No new dependency.

## Not in this intent
- sqlglot lineage (D101) is not built yet; its tests come with it.
- A lock file for every dependency.

## Open questions
- none
