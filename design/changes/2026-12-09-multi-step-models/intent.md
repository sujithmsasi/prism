# Intent: Multi-step models for base and master

- Date: 2026-12-09
- Owner: data engineer in a domain team
- Status: approved 2026-12-09 (design D94)
- Ticket: none

## Problem
Master tables are built today by long hand-written Spark scripts: a chain of temporary views, a hash and anti-join,
and a create-or-merge. The Models page can express one SELECT (a visual mapping or SQL), so a master with many
inputs and intermediate results cannot be authored, previewed step by step or loaded as declared.

## Outcome
A model can be built as named, typed steps (latest per key, derive, join, pivot, aggregate, union, SQL) with
declared parameters, previewed per step, and loaded as declared (merge with record hash, full, append; behaviour
when no rows; write, audit, publish), from the model designer's Steps tab.

## Result checked on one real case
`finance_accounting.merchant_activity` (master, in the repo): six steps over APS transactions and cards, every step
previewed with rows and a sample, a merge run that writes 20 rows, a second run that leaves all 20 unchanged.

## Constraints
- D94 design; D50/D51 model spec, store and DuckDB engine; D66 Spark SQL through sqlglot.
- No new dependencies; existing mapping and SQL models load and run as before.

## Not in this intent
- As a domain engineer, I publish a model as `prism-model/v1` with its Glue template (next slice; LUMEN's model runner).
- As a domain engineer, I import an existing Glue script as a draft multi-step model (separate change).
- As an operator, workflows chain models and loads (separate change).
- Column lineage per step (D101), checkpoints and `read: changes` in LUMEN.

## Open questions
- Listed under D115 in `docs/decisions.md`.
