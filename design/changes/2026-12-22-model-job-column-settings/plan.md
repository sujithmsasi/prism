# Plan: a model job config names the columns its object inputs are read by

- Spec: `./spec.md`
- Branch: `feature/prism-model-input-settings`, base `feature/prism-demo` at 5fad2f5

## Steps
1. Failing test A1 in `tests/test_model_publish.py`, committed first.
2. Failing test A2 to A4 in `tests/test_model_compiled.py`, committed first.
3. `job_bundle.column_settings`, used by object, run group and model job configs; `column_settings` check in
   `prism_check.py`; D181 and the two docs pages.
4. Review fixes: test A5 across all three job configs, the check names each missing setting, plan and docstring.
5. `make verify`, test record, pull request into `feature/prism-demo`.

## Not touched
- Object and run group job config shape (same output, now from one function).
