# Test record: exact Salesforce record counts and complete Bulk reads

- Spec: `./spec.md`
- Commit: the branch head of `feature/prism-salesforce-record-counts`
- Where: Linux, Python 3.13, Node 22
- Recorded by: verifier, 2026-12-10

## make verify
```
PASS          python tests                       935 passed, 23 skipped [66s]
NOT OBSERVED  skipped python tests               23 skipped: 13 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'
PASS          web build (type check + bundle)     [9s]
PASS          web tests                          198 passed [9s]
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
| A1 | PASS | `test_import_states_the_exact_record_count_not_the_cached_one` |
| A2 | PASS | `test_import_falls_back_to_the_cached_count_when_count_fails` |
| A3 | PASS | `test_a_bulk_read_shorter_than_the_job_fails_and_lands_nothing` |
| A4 | PASS | `salesforce.test.tsx`: "lists objects, marks imported ones and imports with the chosen API" |

A1 to A3 failed before the fix (commit "Add failing tests for exact record counts and complete Bulk reads").

## Not observed
- The real org: the cloud container has no signed-in org.
