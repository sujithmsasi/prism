# Plan: request example scope (D173)

1. Failing tests first: `tests/test_request_example_scope.py` (A1-A5).
2. `model_spec.ModelExample.request` (optional). `modelling.run_example`: `compare` (closest row, differing
   columns) and plainer messages.
3. `request_delivery`: `earlier_examples`, `scoped_examples`, `_scope_tests`; used by `verify`, `change_report`,
   `tests_for_build` and, through `_examples_into_build`, `lines_needing_examples`. `draft_examples` stamps the
   request and renames a clash with an earlier example.
4. Page: `ExampleDiff` table on a failing line; "written for REQ-n" in the Build tests table. Vitest for both.
5. D173 in `docs/decisions.md`; `make verify`.
