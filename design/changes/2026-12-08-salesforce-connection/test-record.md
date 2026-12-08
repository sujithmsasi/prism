# Test record: Salesforce objects imported from a live connection

- Spec: `./spec.md`
- Commit: branch head of `feature/prism-salesforce-connect` (uncommitted tree verified, then committed unchanged)
- Where: Linux, Python 3.13, Node 22; local engine
- Recorded by: verifier, 2026-12-08

## make verify
```
PASS          python tests                       750 passed, 21 skipped [54s]
NOT OBSERVED  skipped python tests               21 skipped: 13 x Spark engine not available: PySpark is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'; 2 x cfn-lint is not installed
PASS          web build (type check + bundle)     [8s]
PASS          web tests                          163 passed [9s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file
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
| A1 | PASS | Running app (Playwright, Chromium): system `crm` added with Salesforce, Use the demo org, banner "Signed in with client credentials: 7 queryable objects (API v68.0)" |
| A2 | PASS | Running app: Account and Opportunity imported as drafts ("Imported 2 of 2 objects"); editor shows key id, watermark system_modstamp, Deleted records "queryAll with IsDeleted", no billing_address column; `test_import_drafts_bulk_and_pubsub_objects_from_the_describe` |
| A3 | PASS | Running app: Import with Pub/Sub API hides Payment__c; Invoice__c imported; channel asserted in the same test |
| A4 | PASS | `test_a_refused_token_is_renewed_once_and_the_call_repeated` |
| A5 | PASS | `test_a_blocked_password_flow_points_to_the_recommended_flows` |
| A6 | PASS | `test_salesforce_job_config_names_its_secret_and_api_version` |
| A7 | PASS | `test_secrets_and_tokens_stay_out_of_the_log`; the app log of the walk-through holds neither the demo secret nor a token |

## Also seen
The editor of a new draft calls `GET /api/objects/<domain>/<object>` and gets 404 (no live spec yet); this is
existing behaviour for every new object, not new here.

## Not observed, and who checks it
- Sign-in against a real Salesforce org (client credentials or JWT on an external client app) -> domain engineer,
  on a Developer Edition org from the Windows laptop.
- Spark, boto3, anthropic and cfn-lint skips; gitleaks and personal patterns -> unchanged by this change.
