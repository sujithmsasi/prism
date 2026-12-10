# Test record: Salesforce onboarding from the org, paged list, named connections

- Spec: `./spec.md`
- Commit: the branch head of `feature/prism-salesforce-onboarding-ux`
- Where: Linux, Python 3.13, Node 22
- Recorded by: verifier, 2026-12-10

## make verify
```
PASS          python tests                       948 passed, 23 skipped [65s]
NOT OBSERVED  skipped python tests               23 skipped: 13 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'
PASS          web build (type check + bundle)     [8s]
PASS          web tests                          208 passed [10s]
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
| A1 | PASS | web: "fetches the org's objects, names the object and drafts it from its describe" |
| A2 | PASS | web: "explains the default strategy and refuses an object already in PRISM" |
| A3 | PASS | web: "lists only objects with a change event channel for the Pub/Sub API" |
| A4 | PASS | web: "asks for the connection first, and can fall back to typed columns" |
| A5 | PASS | `test_wizard_import_takes_the_object_name_and_full_every_run`, `test_wizard_import_defaults_to_a_full_first_pull_then_incremental`, `test_wizard_import_refuses_a_bad_or_taken_object_name` |
| A6 | PASS | web: "opens without reading the org's objects", "pages a long object list, clamping a page past the end" |
| A7 | PASS | `test_a_system_keeps_named_connections_each_with_its_own_secret`, `test_objects_import_and_publish_through_their_connection`, `test_run_now_signs_in_through_the_objects_named_connection`, `test_named_connections_through_the_api`, `test_named_connections_on_a_repo_system_are_kept_in_this_workspace` |
| A8 | PASS | `test_a_connection_in_use_cannot_be_removed`, `test_an_unused_connection_is_removed_with_its_secret`, `test_connection_names_are_checked` |
| A9 | PASS | web: "switches between named connections and imports through the chosen one (D124)", "adds a named connection", "reads the org of the chosen named connection (D124)" |
| A10 | PASS | Running app on the demo org (Playwright): Connection and objects opened with only the PRISM list and Browse; Browse listed 7 objects with the paging footer; the service_org connection switched; New object (Bulk API) fetched the objects, picked Opportunity and "Create draft from the org" opened the drafted spec (14 columns, key Id, SystemModstamp watermark, queryAll deletes, "25 records at import") |

## Not observed
- A real Salesforce org: no signed-in org is available from the test machine; the demo org ran the same code paths.
- Skipped Python tests, gitleaks and personal patterns, as listed above.
