# Test record: all 10 acceptance lines pass

- Spec: `./spec.md`
- Commit: 213930c on `feat/project-thread-akeo6f`, with `feature/prism-demo` merged in. After it, only this record changed
- Where: Linux, Python 3.13.18, Node v22.24.0, local engine. PySpark was not installed
- Recorded by: the author of the change, 2026-12-23. The reviewer agent ran. Its six blocking findings are fixed, and each has
  a test. The verifier agent did not run

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Run as `python scripts/verify.py`, with the Python tests on four workers.
```
PRISM verify summary: commit 213930c, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2359 passed, 123 skipped, 4 warning [182s]
NOT OBSERVED  skipped python tests               123 skipped: 108 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             11 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [18s]
PASS          web tests                          499 passed [30s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed: https://github.com/gitleaks/gitleaks
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file (or only blank lines): add your personal details, one per line
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
------------------------------------------------------------------------
RESULT: PASS (3 not observed)
```

## Acceptance lines
The app ran on a throwaway root with synthetic data, walked in Chromium. The model was a base model with 187 lines of SQL.
Screenshots are kept outside the repo. The walk was before the
merge of `feature/prism-demo`. The code of this change is the same after it, but for two notes and a comment.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | The SQL was the same 6,413 characters after opening Visual and coming back |
| A2 | PASS | `tests/test_sql_view.py`. In the app: all six parts of the model |
| A3 | PASS | The diagram goes from three inputs to the result, and a click on `apa_c` shows that part |
| A4 | PASS | One expression changed: 1 of 187 lines is different. On SQL written by hand, with comments and `::varchar`, one line changed too |
| A5 | PASS | `TRIM(a.merchant_account` was refused beside its box |
| A6 | PASS | `TRIM(a.nope)` gave "This SQL does not build yet", with the reason |
| A7 | PASS | Suggested, saved, page loaded again, "Bring it back": the same SQL |
| A8 | PASS | The SQL tab of the mapping shows its SQL. `web/src/pages/sqlVisual.test.tsx` presses "Edit this SQL" |
| A9 | PASS | `merchant_activity` shows its steps, with nothing to change |
| A10 | PASS | An edit followed at once by "Save draft" was in the saved SQL. The other cases are in both test files |

## Also seen
- 509 edits were made one by one on the SQL of the seeded models, the tests and the model above. None was refused without a
  good reason, and none changed other lines.
- A diagram with more than five columns is wider than the page and scrolls.

## Not observed, and who checks it
- Spark tests: PySpark is not installed here. The change reads and edits SQL text and does not touch the Spark engine -> owner, on a
  machine that has it
- Live AI and AWS tests: the packages are not installed here -> owner
- Personal patterns and secrets scan: no `.scrub-patterns` file and no gitleaks here -> owner, before the code is copied
