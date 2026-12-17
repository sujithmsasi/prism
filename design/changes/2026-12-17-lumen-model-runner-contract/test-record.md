# Test record: PRISM ships each model's Spark SQL to LUMEN

- Branch feature/prism-model-compiled-sql, base 5ff8aaa
- Date: 2026-12-17

## make verify
```
PRISM verify summary: Linux, Python 3.13.18, Node v22.23.5 (PySpark 4.1.4 and Java installed, so the Spark tests ran)
PASS          python tests                       1197 passed, 14 skipped
NOT OBSERVED  skipped python tests               14 skipped: anthropic, cfn-lint, boto3, grpc not installed
PASS          web build (type check + bundle)
PASS          web tests                          323 passed
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file in this checkout
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
RESULT: PASS (3 not observed)
```

## Acceptance
| # | Result | Evidence |
|---|---|---|
| A1 to A9 | PASS | `tests/test_model_compiled.py` |
| A10 | PASS | `tests/test_model_compiled.py`, in PRISM's Spark session with Iceberg's SQL extensions on: values written at the marked places, row count equals the local build, the rule holds |
| A11 | PASS | `tests/test_model_compiled.py` |
| A12 | PASS | `tests/test_model_compiled.py`: Spark reads back a quoted string with a backslash, a date, a decimal, an integer, a boolean and a NULL |
| A13 | PASS | `tests/test_model_inputs_engines.py`: failed first on e38b995 with UNBOUND_SQL_PARAMETER, passes with the binder |
