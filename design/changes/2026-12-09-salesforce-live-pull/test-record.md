# Test record: pull real Salesforce records on Run now

- Spec: `./spec.md`
- Commit: the branch head of `feature/prism-salesforce-live-pull`
- Where: Linux, Python 3.13, Node 22; Chromium through Playwright
- Recorded by: verifier, 2026-12-09

## make verify
```
PASS          python tests                       916 passed, 23 skipped [61s]
NOT OBSERVED  skipped python tests               23 skipped: 13 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'
PASS          web build (type check + bundle)     [9s]
PASS          web tests                          197 passed [10s]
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
| A1 | PASS | `test_rest_query_follows_next_records_url_and_query_all_adds_deleted_rows` |
| A2 | PASS | `test_bulk_query_polls_then_reads_csv_pages_by_locator_and_deletes_the_job` (waits 2, 4, 8 s; 3 pages) |
| A3 | PASS | `test_bulk_job_failure_and_unsupported_fields_are_explained`, `test_bulk_job_that_runs_too_long_is_aborted` |
| A4 | PASS | `test_run_now_pulls_the_object_then_only_changes_with_deletes[bulk_api]` and `[rest_api]`: 25 loaded; a second pull finds nothing; demo changes load 7 (2 new, 4 updated counting the delete, 1 deleted, 1 skipped), 26 current |
| A5 | PASS | `test_full_extract_snapshot_closes_records_purged_in_the_org` |
| A6 | PASS | `test_key_compare_closes_ids_deleted_for_good` |
| A7 | PASS | `test_large_pulls_are_split_into_parts` |
| A8 | PASS | `test_a_bulk_job_failure_stops_the_run_and_keeps_the_watermark` |
| A9 | PASS | `test_appflow_objects_still_simulate`, `test_pubsub_objects_still_do_not_run_locally` |
| A10 | PASS | Running app on port 8010, demo org: Account imported with the REST API and Opportunity with the Bulk API, published; Run now listed the pull options, the first pull loaded 25 rows, Change records in the demo org, then pull loaded 7 (+2 new, 4 changed, 1 unchanged, 1 removed) for each |

## Not observed
- A real Salesforce org: the cloud container has no signed-in org. The same client code ran against the demo org only.
