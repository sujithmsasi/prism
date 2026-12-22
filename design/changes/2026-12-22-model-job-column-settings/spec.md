# Spec: a model job config names the columns its object inputs are read by

- Intent: `./intent.md` (approved 2026-12-22)
- Status: approved 2026-12-22
- Decisions: D181 (relies on D129, D155)

## Design
- `prism/core/job_bundle.py`: `column_settings(settings)` builds `landing_columns` and `scd2` (columns, flags,
  open end) from config. Object, run group and model job configs all use it; the model keeps `audit_columns` too.
- `prism/core/domain_repo_files/prism_check.py`: `column_settings` check (PRISM-MODEL-02) for model job configs
  that read an object.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | a model that reads an object, config with changed column names and flag value | render | `settings` has `audit_columns`, `landing_columns` and `scd2` with the changed names, same shape as an object job config |
| A2 | test (python) | that model's job config in a domain repository | PR check | `column_settings` passed |
| A3 | test (python) | the job config with `landing_columns` and `scd2` taken out | PR check | failed; the reason names the missing settings and says to publish the model again |
| A4 | test (python) | the job config reading only models | PR check | not applicable |
| A5 | test (python) | an object, a run group and a model, config with renamed columns | render | the same `landing_columns` and `scd2` in all three; the model also has `audit_columns` |

## Tests to write first
- `tests/test_model_publish.py` (A1), `tests/test_model_compiled.py` (A2 to A4), `tests/test_run_groups.py` (A5).

## Standards check
- tests-and-verify, data-standards, decisions-log (D181), company-free, plain-language (check reason).

## Risks and rollback
- A model published before D181 that reads an object fails `column_settings` until it is published again.
- Rollback: revert the D181 commits; the runtime then refuses models that read objects again.
