# Test record: Lambda start mode per object works in tests, API and UI

- Spec: `./spec.md`
- Commit: e7bf282 on `feature/prism-lambda-start-mode` (tree clean before the run)
- Where: Linux 6.18, Python 3.13.18, Node v22.23.5; local engine (PyIceberg), no Spark; cfn-lint installed in the venv
- Recorded by: verifier agent, 2026-12-09

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
```
========================================================================
PRISM verify summary: commit e7bf282, Linux 6.18.44-fc-v1401, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       794 passed, 19 skipped, 1 warning [72s]
NOT OBSERVED  skipped python tests               19 skipped: 13 x Spark engine not available: PySpark is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'
PASS          web build (type check + bundle)     [8s]
PASS          web tests                          169 passed [8s]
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
The app ran with throwaway data: `config.example.yaml` copied to a temp folder with `paths.landing`,
`paths.warehouse` and a SQLite `metadata_db_url` there, `python -m prism --config <temp>/config.yaml serve --port 8010`,
GitHub token env vars unset so the preview made no GitHub call. The domain was linked to
`example-org/finance-accounting-aws` (LUMEN 0.3.1) through `PUT /api/domains/finance_accounting` in that temp workspace.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `pytest tests/test_qlik_lambda_split.py -k ...`: `test_default_start_is_the_orchestrator PASSED`. In the running app, the default preview of `payment_in_transit` (adapter `lambda_glue_split`) had `Function` and `DatalakeJob` only (no `FileArrivalRule`, `CatchUpRule`, `FunctionEventInvokeConfig`, `DatalakeFailureRule`) and job trigger `{'start': 'orchestrator', 'landing': {'bucket_parameter': 'LandingBucket'}}`. |
| A2 | PASS | `test_file_arrival_adds_the_rule_catch_up_and_alerts PASSED`, `test_split_template_passes_cfn_lint[orchestrator] PASSED`, `test_split_template_passes_cfn_lint[file_arrival] PASSED` (cfn-lint present at `.venv/bin/cfn-lint`, so not skipped). |
| A3 | PASS | `test_job_start_api_round_trip PASSED`, and in the running app: `GET .../payment_in_transit/job-start` -> `start: orchestrator, applies: true`, 2 options. `PUT {"start":"file_arrival"}` -> HTTP 200, `start: file_arrival, set_by: local user`; GET returns the same; stored in `<temp warehouse>/_prism/job_start/finance_accounting.json`. Preview then had all six resources (`Function`, `DatalakeJob`, `FileArrivalRule`, `CatchUpRule`, `FunctionEventInvokeConfig`, `DatalakeFailureRule`), the trigger gained `file_arrival` (key wildcard `landing/finance_accounting/fin/payment_in_transit/payment_in_transit__ct_*.csv`), `catch_up_minutes: 30` and `alerts.topic_parameter: AlertTopicArn`, plus a warning asking to set `AlertTopicArn` in `prism/deploy/parameters.json`. `PUT` on `paninfo` (jdbc) -> HTTP 400 `only file and CDC objects can start when a file lands, not jdbc`; `GET paninfo` -> `applies: false`; `GET nope` -> 404. |
| A4 | PASS | `test_buildspec_always_passes_landing_bucket_and_alert_topic PASSED`, `test_earlier_unedited_buildspec_and_workflow_are_brought_up_to_date PASSED`. |
| A5 | PASS | `test_check_needs_an_alert_topic_for_file_arrival PASSED`. |
| A6 | PASS | `npx vitest run src/components/jobStart.test.tsx`: `3 passed`. In the running app (Playwright Chromium, signed in as demo user `engineer`), `#/objects/finance_accounting/payment_in_transit/spec`, Domain repository panel: `Starts \| Orchestrator (Control-M) invokes it \| Default \| Change start` (`evidence/a6-starts-default.png`). Change start -> picked "A new landing file starts it" -> Save: PUT 200 `"file_arrival"`; row read `Starts \| A new landing file starts it \| Own setting` with the EventBridge/AlertTopicArn text (`evidence/a6-starts-file-arrival.png`), and still so after a page reload. The jdbc object `paninfo` shows the Domain repository panel with no Starts row. |

## Also seen
- Browser console: one `401 (Unauthorized)` resource error, which the server log matches to `GET /api/auth/me -> 401`
  before sign-in. No other console errors or warnings.
- Server log warnings were all expected: the preview could not read GitHub (no token, by design for this run) and
  the deliberate 400 (jdbc) and 404 (unknown object) refusals.
- With the temp config the app log still went to `logs/prism.log` in the repo folder (gitignored); the
  temp config copied the example's relative log path.
- Screenshots in `evidence/` hold only synthetic data and the example repository name; nothing personal.

## Not observed, and who checks it
- 13 Spark, 3 boto3 and 3 anthropic tests skipped by `make verify` (none named in this spec) -> developer, on a
  machine with PySpark, Java 17, boto3 and anthropic installed, before merge.
- Scrub: secrets (gitleaks not installed) and personal patterns (no `.scrub-patterns`) -> repo owner, with
  gitleaks and their own `.scrub-patterns`, before copying the repo out (`make scrub`).
- The template deployed in a real AWS account (EventBridge rule firing on a landed file, SNS alert on a failure)
  is outside this spec's lines and was not run -> platform engineer, in the first preprod deployment.

## After review and the AppFlow merge (75a2cf7)
- The decision is renumbered D113 (D112 is AppFlow ingestion) and the alert check is `PRISM-DEPLOY-03` (AppFlow's landing bucket check holds `PRISM-DEPLOY-02`).
- A D97 job config with `file_arrival` and no `start` keeps its rule when re-rendered and still needs an alert topic: `test_a_d97_job_config_without_start_still_starts_on_file_arrival` (failed before the fix, passes after).
- An AppFlow load, started by a finished flow run, gets the alert topic: `test_a_flow_run_started_load_sends_failures_to_the_alert_topic`.
- `python scripts/verify.py` at 75a2cf7: python tests 819 passed, 19 skipped; web build PASS; web tests 178 passed; RESULT: PASS (3 not observed: gitleaks, `.scrub-patterns`, skipped Spark/boto3/anthropic tests).
