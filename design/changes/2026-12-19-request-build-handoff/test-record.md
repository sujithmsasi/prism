# Test record: request builds read the real rows, and the engineer owns the build after the spec

- Spec: `./spec.md`
- Run: 2026-12-19, Linux, Python 3.13, Node 22

## Acceptance lines
| # | Result | Evidence |
|---|---|---|
| A1 | PASS | `tests/test_spark_only_inputs.py::test_a_spark_only_object_is_read_by_the_local_engine` |
| A2 | PASS | `test_local_rows_come_first_when_both_engines_have_the_object` |
| A3 | PASS | `test_an_unreadable_spark_table_falls_back_to_the_sample` |
| A4 | PASS | `tests/test_requests.py::test_a_check_that_fails_on_sample_rows_waits_for_data` |
| A5 | PASS | `tests/test_requests.py::test_failing_check_blocks_and_send_back_rebuilds` (inputs loaded from the sample database) |
| A6 | PASS | `requests.test.tsx` "checks on sample rows ask for data first, not a fix" |
| A7 | PASS | `tests/test_request_assignees.py::test_accepting_the_spec_hands_the_build_to_the_engineer` |
| A8 | PASS | `test_a_fix_that_changes_the_spec_goes_back_to_the_steward_then_to_the_engineer`, API test |
| A9 | PASS | `test_send_to_review_names_the_reviewer_and_a_second_round_goes_back_to_them` |
| A10 | PASS | `requests.test.tsx` "the steward waits for the engineer and sees no next step to do" |
| A11 | PASS | `requests.test.tsx` "the engineer can ask to change the spec with a note" |

The Adyen case: the SQL of the request's second build, run with DuckDB on the Spark datalake rows of the three
inputs (176, 40 and 50 rows), gave 50 rows, 40 payments, 10 refunds, 47 settled, and both check cases matched.
Not observed: the same request run again in the running app on the laptop that holds the data.

## make verify
```
PRISM verify summary: commit 4a948f8, Linux 6.18.44-fc-v3140, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       1303 passed, 41 skipped, 1 warning [126s]
NOT OBSERVED  skipped python tests               41 skipped: 27 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [11s]
PASS          web tests                          362 passed [15s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed: https://github.com/gitleaks/gitleaks
PASS          scrub: personal patterns
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
------------------------------------------------------------------------
RESULT: PASS (2 not observed)
```
