# Test record: listen to Salesforce Pub/Sub change events on Run now

- Spec: `./spec.md`
- Commit: the branch head of `feature/prism-salesforce-pubsub-listen`
- Where: Linux, Python 3.13, Node 22; Chromium through Playwright; `grpcio`, `protobuf`, `fastavro` installed
- Recorded by: verifier, 2026-12-09

## make verify
```
PASS          python tests                       926 passed, 23 skipped [64s]
NOT OBSERVED  skipped python tests               23 skipped: 13 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'
PASS          web build (type check + bundle)     [8s]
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
| A1 | PASS | `test_last_change_per_record_wins_and_overflow_is_flagged` |
| A2 | PASS | `test_pubsub_objects_run_locally_with_listen_options` |
| A3 | PASS | `test_initial_pull_then_a_listen_loads_changes_and_deletes` (7 events, 6 read again, 1 closed and stored on the run, 26 current, touched record skipped; the next listen finds nothing); `test_demo_listen_after_an_app_restart_still_hears_the_changes` |
| A4 | PASS | `test_a_listen_with_only_deletes_records_a_run`, `test_a_record_changed_then_purged_before_the_read_is_closed` |
| A5 | PASS | `test_a_channel_not_selected_for_cdc_is_explained` |
| A6 | PASS | `test_grpc_subscriber_talks_to_a_pubsub_server` (in-process gRPC server; the message classes were also checked byte for byte against classes generated from the published proto) |
| A7 | PASS | `test_missing_libraries_name_the_extra` |
| A8 | PASS | Running app on port 8010, demo org: Contact imported with the Pub/Sub API and published; Run with listed the two listen windows, Pull the whole object and Change records in the demo org; the pull loaded 25 rows; the demo listen loaded 6 rows: +2 new, 3 changed, 1 unchanged, 1 removed |

## Found in the running app and fixed
- The Runs tab did not show records closed after the file loaded (the response had them, the stored run did not). Stored runs now get the closed count; the same gap existed for full snapshots and JDBC key compare, fixed the same way.
- After an app restart the demo org starts its event numbers again, so a demo listen from the stored replay id heard nothing. A demo listen now starts from the demo org's newest event when the stored id is past it.

## Not observed
- A real Salesforce org and the real Pub/Sub endpoint: the cloud container has no signed-in org. The gRPC client ran against an in-process server that speaks the same messages.
