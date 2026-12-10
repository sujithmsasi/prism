# Test record: pages answer quickly after sign-in, also while a run is going

- Spec: `./spec.md`
- Commit: the branch head of `feature/prism-page-load-speed`
- Where: Linux, Python 3.13, Node 22
- Recorded by: verifier, 2026-12-10

## make verify
```
PASS          python tests                       954 passed, 24 skipped, 1 warning [95s]
NOT OBSERVED  skipped python tests               24 skipped: 13 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [13s]
PASS          web tests                          208 passed [16s]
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
| A1 | PASS | `test_unchanged_specs_are_parsed_once_and_callers_get_their_own_copy` |
| A2 | PASS | `test_drafts_are_read_again_only_when_their_file_changes` |
| A3 | PASS | `test_page_counts_do_not_wait_for_a_run` |
| A4 | PASS | `test_page_counts_create_no_tables` |
| A5 | PASS | `test_health_opens_no_engine` |
| A6 | PASS | `test_java_version_is_asked_once_per_binary` |
| A7 | PASS | `test_warm_up_loads_the_engine_in_the_background` |
| A8 | NOT OBSERVED | needs the Windows laptop after pulling; on Linux with a copy of its warehouse, warm medians went from portfolio 61 ms, system page 71 ms, sidebar 22 ms to 9.5 ms, 12.6 ms and 8.1 ms |

The seven tests fail on the base branch and pass on this branch. Spark engine tests were skipped here (no PySpark), so the
Java probe cache was seen only through its unit test.
