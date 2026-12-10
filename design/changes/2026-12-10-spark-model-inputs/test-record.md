# Test record: a model verifies on Spark when it verifies locally

- Spec: `./spec.md`
- Commit: b0367f1 on `feature/prism-spark-model-inputs`
- Where: Linux, Python 3.13, Node 22; local engine and Spark (PySpark 4.1.4, Java 21, Iceberg 1.11.0)
- Recorded by: verifier, 2026-12-10

## make verify
```
PRISM verify summary: commit 496016c + uncommitted changes, Linux 6.18.44-fc-v1478, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       972 passed, 11 skipped [206s]
NOT OBSERVED  skipped python tests               11 skipped: 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [10s]
PASS          web tests                          228 passed [12s]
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
The Spark tests ran (none of the 11 skips is a Spark test). `make scrub` with personal patterns then passed on
b0367f1 (secrets not observed: no gitleaks).

## Acceptance lines
| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `test_synthetic_input_carries_batch_id_and_load_time`, `test_sample_input_keeps_columns_a_spec_already_names`; both failed on the commit before the fix |
| A2 | PASS | `test_spark_synthetic_input_has_the_load_time` (Spark); failed before the fix with the reported error |
| A3 | PASS | `test_spark_reads_the_local_datalake_before_spark_loads_the_object` (Spark) |
| A4 | PASS | `test_spark_applies_input_filter_and_history_like_local` (Spark); before the fix the filter was ignored |
| A5 | NOT OBSERVED | needs the reported model and its data on the Windows laptop |

## Not observed, and who checks it
- A5 -> data engineer, on the laptop after pulling the branch
