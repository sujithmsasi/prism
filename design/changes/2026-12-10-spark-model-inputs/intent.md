# Intent: a model verifies on Spark when it verifies locally

- Date: 2026-12-10
- Owner: data engineer building base models in PRISM
- Status: approved 2026-12-10
- Ticket: none

## Problem
A base model whose SQL picks the latest row per key by `load_timestamp` verified on the local engine and failed on
the Spark engine with `UNRESOLVED_COLUMN ... load_timestamp`. One of its three inputs had been loaded only by the
local engine, so Spark read that input from the synthetic sample, which carries only the business columns. Spark
also ignored an input's `read: history` and `filter`.

## Outcome
On both engines an input has the same columns (business columns, batch id, load time) and the same rows: Spark's
own datalake when Spark loaded the object, else the local datalake, else the synthetic sample, which now carries
the batch id and load time too. Filters and history reads apply on Spark.

## Result checked on one real case
The reported model shape (three Adyen inputs, latest row by load time) verifies on Spark after the object was
loaded only locally, with the same rows as the local engine.

## Constraints
- D64 (each engine keeps its own tables), D66 (model SQL converted with sqlglot), engines-and-providers skill.

## Not in this intent
- Model publish to the domain repository (separate change).

## Open questions
- none
