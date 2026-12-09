# Spec: Lambda start mode per object (D113)

## Design
- `prism/core/job_start.py`: per-object start mode in `warehouse/_prism/job_start/<domain>.json`, `orchestrator`
  (default, not stored) or `file_arrival` (file and CDC objects only). Renamed and forgotten with the object.
- `job_bundle.split_block`: `trigger.start` is the mode; `trigger.landing.bucket_parameter` always; `file_arrival`
  (key filter), `catch_up_minutes` and `alerts.topic_parameter` only for `file_arrival`.
- Template (`lambda_glue_split`): always `Function` and `DatalakeJob`. With `file_arrival`: `FileArrivalRule` and
  permission (when `LandingBucket` is set), `CatchUpRule` and permission, `FunctionEventInvokeConfig` (2 retries,
  on-failure destination `AlertTopicArn` when set), `DatalakeFailureRule` (Glue FAILED, TIMEOUT, ERROR to the
  topic, when set) and `LUMEN_ALERT_TOPIC_ARN` on the Lambda.
- New shared parameter `AlertTopicArn` (empty default). The buildspec always passes it; the workflow passes
  `ALERT_TOPIC_ARN`; unedited earlier copies are brought up to date.
- Parameter file: a split publish adds an empty `LandingBucket`; a file-arrival publish also adds `AlertTopicArn`.
- Check script `PRISM-DEPLOY-03`: a parameter file that sets `LandingBucket` while a job starts on file arrival
  must set `AlertTopicArn`.
- API `GET/PUT /api/objects/{domain}/{name}/job-start`; UI: a "Starts" row under the LUMEN release in the object's
  Domain repository panel, for file and CDC objects.

## Acceptance
- A1 (test) A split job's template has only the Lambda and the Glue job by default, and its job config says
  `start: orchestrator`. Test: `test_default_start_is_the_orchestrator`.
- A2 (test) With file arrival chosen, the template adds the rule, catch-up, failure destination and Glue failure
  rule, and cfn-lint passes. Tests: `test_file_arrival_adds_the_rule_catch_up_and_alerts`,
  `test_split_template_passes_cfn_lint`.
- A3 (api) PUT `job-start` with `file_arrival` on `payment_in_transit` is saved and changes the preview; a JDBC
  object refuses it. Test: `test_job_start_api_round_trip`.
- A4 (test) The buildspec passes `AlertTopicArn` even when empty; the D97 buildspec is brought up to date. Tests:
  `test_buildspec_always_passes_landing_bucket_and_alert_topic`,
  `test_earlier_unedited_buildspec_and_workflow_are_brought_up_to_date`.
- A5 (test) The check fails a parameter file with `LandingBucket` and no `AlertTopicArn` when a job starts on file
  arrival, and passes otherwise. Test: `test_check_needs_an_alert_topic_for_file_arrival`.
- A6 (ui) The object page shows "Starts" with the orchestrator by default and saves file arrival. Test:
  `web/src/components/jobStart.test.tsx`.

## Decisions
- D113 in `docs/decisions.md`, revising D97's default trigger. No new dependencies.
