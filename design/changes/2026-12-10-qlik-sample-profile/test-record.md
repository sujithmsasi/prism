# Test record: CDC sample profiled at the source details step

- Spec: `./spec.md`
- Commit: 409b5ff on `feature/prism-qlik-sample-profile` (clean tree)
- Where: Linux, Python 3.13, Node 22, Chromium (Playwright) at 1600x1100
- Recorded by: verifier, 2026-12-10

## make verify
```
PASS          python tests                       955 passed, 24 skipped [97s]
NOT OBSERVED  skipped python tests               24 skipped: 13 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [15s]
PASS          web tests                          230 passed [16s]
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
| # | Status | Evidence |
|---|---|---|
| A1 | PASS | python: `test_onboard.py::test_suggestions` lines for `__ct`, dated and versioned names |
| A2 | PASS | python: `test_source_types.py::test_qlik_change_file_profiles_and_names_the_object` |
| A3 | PASS | python: `test_onboard.py` onboarding flow, the same content uploaded again names `adyen_payout_summary` and its batch |
| A4 | PASS | web: "shows the columns, names the object from the file and says the file was loaded before" |
| A5 | PASS | web: "shows why a sample cannot be profiled instead of only its file name" |
| A6 | PASS | web: same test as A4 ("Name the object to create the draft.", "... already exists: pick another object name.") |
| A7 | PASS | Running app: `adyen_test_qlik` onboarded and loaded from the synthetic change file, then New object, CDC (Qlik) on adyen with the same file: 8 rows profiled, 16 columns, seven Qlik change column badges, Object name `adyen_receive`, warning naming `finance_accounting.adyen_test_qlik` and its batch. Screenshot in project files `qlik-sample-profile/`. |

## Not observed
- The person's Windows laptop (judged from the log there: upload 200, no profile request until the draft).
- Skipped Python tests, gitleaks and personal scrub patterns, as listed above.
