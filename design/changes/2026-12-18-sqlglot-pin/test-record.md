# Test record: pin sqlglot and keep the compiled Spark SQL in files

- Spec: `./spec.md`
- Commit: `feature/prism-sqlglot-pin` at 96b9bc4
- Where: Linux, Python 3.13.18, Node 22.23.5; local engine
- Recorded by: verifier, 2026-12-18

Status per line: PASS (seen, with evidence), FAIL (seen failing) or NOT OBSERVED (not run, with the reason).

## make verify
```
PRISM verify summary: commit 96b9bc4, Linux 6.18.44-fc-v2836, Python 3.13.18, Node v22.23.5
PASS          python tests                       1282 passed, 32 skipped [123s]
NOT OBSERVED  skipped python tests               32 skipped: 27 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [11s]
PASS          web tests                          356 passed [17s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file (or only blank lines)
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
RESULT: PASS (3 not observed)
```

## Acceptance lines
| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `test_sqlglot_is_pinned_to_one_minor_release` |
| A2 | PASS | `test_compiled_spark_sql_of_seeded_models_is_unchanged` (3 seeded models) |
| A3 | PASS | `test_readable_sql_of_seeded_models_is_unchanged` |
| A4 | PASS | `test_duckdb_constructs_become_the_same_spark_sql` (10 cases) |
| A5 | PASS | Manual run: with sqlglot 30.39.0 only the pin test fails (the SQL is the same); with 25.34.0 the pin test, `merchant_activity` (compiled and readable) and the DuckDB cases fail. 30.41.0 put back after. |

## Not observed
- The Spark engine running the compiled SQL: PySpark is not installed here (the Spark tests are skipped).
