# Spec: PRISM ships each model's Spark SQL to LUMEN

- Intent: `./intent.md` (approved 2026-12-17)
- Status: approved 2026-12-17
- Decisions: D155 (relies on D66, D103, D115, D129)

## Design
- `prism/core/modelling.py`: `spark_compiled(settings, spec)` plans the model over empty inputs with the right
  columns (as Verify does), converts with `spark_sql`, and converts each filter and active rule with sqlglot.
- `prism/core/job_bundle.py`: `compiled` block with `compiled_digest`; `spec.contract`; `--param_<name>` template
  arguments; `MODEL_RUNNER_SINCE`, `ADAPTER_SINCE`; Glue note from `repo_link.GLUE_LUMEN_SINCE`.
- `prism/core/domain_publish.py`: refuses a model that does not convert. `prism_check.py`: `compiled_sql` check.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | the six-step seeded model | render | `compiled` has dialect, sql, steps in order, inputs, active rules, digest; `spec.contract` named |
| A2 | test (python) | a steps and a sql model | render | `compiled.sql` equals the Spark SQL Verify runs |
| A3 | test (python) | a compiled block | digest | SHA-256 of canonical JSON without the digest field |
| A4 | test (python) | a filter and rule with parameters, four parameters | render | Spark SQL with `:name`; `--param_` args for defaults only; a note for the one with no default |
| A5 | test (python) | an Athena step | render | not in `steps` or as a CTE; read by name |
| A6 | test (python) | SQL that does not convert | preview | refused with the reason and "run Verify" |
| A7 | test (python) | a job on 0.2.3, then 0.3.0, then a config override | render | warning names 0.3.0 only for the older pin |
| A8 | test (python) | constants | read | split 0.2.1, Salesforce 0.5.0, JDBC 0.4.0, Glue 6.1 needs 0.2.3 |
| A9 | test (python) | a model job in a repo, then tampered, then no block | prism_check | passed, failed, failed with the fix |
| A10 | test (spark) | the compiled block, Iceberg extensions on | values written at the marked places, as LUMEN does | same rows as the local build; rules hold |
| A11 | test (python) | Spark text with quotes, back-quoted names, comments, `::` casts | find places, bind | only real parameters; a wrong place or a missing value is refused |
| A12 | test (spark) | one literal of each type, a string with quote and backslash | Spark reads them | the same values and types |
| A13 | test (spark) | merchant_activity with a decimal filter parameter | Run on Spark (preview) | runs and matches the local row count (was UNBOUND_SQL_PARAMETER) |

## Tests to write first
- `tests/test_model_compiled.py`; updates in `tests/test_model_publish.py`, `test_glue_61.py`,
  `test_qlik_lambda_split.py`, `test_salesforce_appflow.py`.

## Standards check
- tests-and-verify, thin-front-ends, decisions-log (D155), company-free, plain-language.

## Risks and rollback
- A model job config published before D155 fails `compiled_sql` until the model is published again.
- Rollback: revert the D155 commits; LUMEN 0.3.0 then has no SQL to run.
- Found while testing A10: Spark 4.1.4 with Iceberg's SQL extensions does not bind named parameters. Agreed
  2026-12-17: PRISM marks the places and the runner writes typed literals there (D155).
