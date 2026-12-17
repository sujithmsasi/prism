# Test record: PRISM ships each model's Spark SQL to LUMEN

- Branch feature/prism-model-compiled-sql, base 5ff8aaa
- Date: 2026-12-17

## make verify
```
PRISM verify summary: Linux, Python 3.13.18, Node v22.23.5 (PySpark 4.1.4 and Java installed, so the Spark tests ran)
PASS          python tests                       1193 passed, 14 skipped, 1 xfailed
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
| A10 | XFAIL (strict) | In a session without Iceberg's SQL extensions the compiled SQL, filter and rule ran with named arguments and matched the local row count. In PRISM's Spark session (Iceberg extensions on) Spark 4.1.4 reports UNBOUND_SQL_PARAMETER for `:name` and `?`; the same happens on Run on Spark for the seeded `merchant_activity`. Binding is open in D155. |
