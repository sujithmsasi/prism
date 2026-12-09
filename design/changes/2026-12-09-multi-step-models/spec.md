# Spec: Multi-step models (D115)

## Design
Design in `docs/master-workflows.md` (Level 1, D94); what is built is recorded in D115.
- `model_spec`: `build.mode: steps` with `steps` (a discriminated union of the seven step types, `from` written as
  in the design) and `output`; `params`; `load`; `table`; input `read` and `filter`. Validation: unique step names,
  a step reads only inputs and earlier steps, a step is not named like an input, built-in parameter names reserved.
- `model_steps`: compiles each step to one SELECT with the columns of what it reads (from DuckDB, LIMIT 0); the
  model's SQL is the chain of steps as CTEs ending with the output; `:name` parameters bound by the engine
  (DuckDB `$name`, Spark named arguments), typed and checked; `when` makes a step empty when false.
- `modelling`: per-step preview (rows, sample, join unmatched and fan-out), declared load (merge, full, append with
  record hash and `delete_missing`), `when_no_rows`, audit before publish recorded on the run, YAML without defaults.
- API: preview takes `params`; run takes `business_date`.
- UI: Steps tab (step list with rows and warnings, a form per step type, step preview), Parameters with test
  values, Load form on Review, run badges for skipped and audited runs.

## Acceptance
- A1 (test) Step specs validate and refuse bad graphs. Tests: `test_steps_spec_validates_and_defaults_output_to_last_step`, `test_invalid_steps`, `test_builtin_parameter_names_are_reserved`.
- A2 (test) Parameters are bound, typed and checked. Tests: `test_params_are_rewritten_outside_strings_and_casts`, `test_param_values_are_typed_and_unknown_ones_refused`, `test_preview_binds_test_values`, `test_undeclared_parameter_is_an_error`.
- A3 (test) Preview reports every step, join fan-out, unused steps, a false `when` and read filters. Tests: `test_preview_reports_every_step`, `test_join_step_reports_fan_out`, `test_unused_step_is_flagged`, `test_step_when_false_is_empty_with_columns`, `test_input_filter_applies_at_read`, `test_step_error_names_the_step`.
- A4 (test) Merge, full and append write as declared; no rows skip or fail; a failed audit writes nothing. Tests: `test_merge_keeps_unchanged_rows_and_counts_changes`, `test_merge_keeps_keys_not_produced_unless_delete_missing`, `test_append_adds_rows`, `test_no_rows`, `test_failed_audit_publishes_nothing`.
- A5 (test) The repo master example builds and its SQL and YAML read well. Test: `test_repo_master_example_builds`.
- A6 (test) The API takes test values and a business date. Test: `test_api_preview_params_and_run_business_date`.
- A7 (Vitest) Steps tab: steps with rows, forms, step preview, parameters to the preview, add step, start from SQL, load form. Tests in `web/src/pages/modelSteps.test.tsx`.
- A8 (app) In the running app, `merchant_activity` opens on its steps, Preview steps shows rows per step, and Run locally merges 20 rows.
