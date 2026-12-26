# Test record: key_unique on CDC objects (D109)

- Date: 2026-12-08, Linux, Python 3.13, Node 22, PySpark 4.1.4 with Java, branch feature/prism-cdc-key-tests
- Failing tests committed first (742fa86): with `key_unique` on the seeded Qlik object, `qlik_changes` stopped at
  staging with "4 keys with more than one distinct row"; `tests/test_cdc_key_tests.py` failed to import the new check.

## make verify
```
PRISM verify summary: commit cd34bd2, Linux 6.18.44-fc-v1362, Python 3.13.18, Node v22.23.5
PASS          python tests                       733 passed, 8 skipped [169s]
NOT OBSERVED  skipped python tests               8 skipped: 3 x could not import 'boto3'; 3 x could not import 'anthropic'; 2 x cfn-lint is not installed
PASS          web build (type check + bundle)     [9s]
PASS          web tests                          158 passed [9s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file (or only blank lines)
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
RESULT: PASS (3 not observed)
```
The Spark engine tests ran (PySpark installed), including the Qlik and DMS comparisons.

## Acceptance lines (local engine, throwaway landing and warehouse)
| # | Result | How |
|---|---|---|
| A1 | PASS | running app: `qlik_initial` (2026-11-29) then `qlik_changes` (2026-11-30) through the run API both "loaded and reconciled"; Tests tab shows staging, datalake and base `key_unique` pass |
| A2 | PASS (pytest only) | `test_dms_full_load_and_changes_pass_key_unique` |
| A3 | PASS (pytest only) | the three tests named in the spec |
| A4 | PASS (pytest only) | `test_two_current_rows_for_a_key_stop_the_run_before_base`, `test_local_engine_finds_keys_with_two_current_rows` |
| A5 | PASS (pytest only) | `test_non_cdc_objects_keep_the_plain_key_test`; full suite unchanged |
| A6 | PASS (pytest only) | Spark tests, including a second current row without the flag |
| A7 | PASS | running app: the `payment_in_transit` editor shows the note; the Adyen editor shows none |
| A8 | PASS (pytest only) | the two drafting tests |

Not observed: the Windows run; LUMEN (its checks are a follow-up).
