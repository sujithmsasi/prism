# Spec: Salesforce through Amazon AppFlow (D112)

## Design
Full design in `docs/salesforce-appflow.md`.
- `spec.AppFlowOptions` and `SalesforceSource.appflow`, with AppFlow's rules (incremental only on a schedule, an
  existing flow names its flow and prefix); `deletes` for `bulk_api` and `appflow`.
- `prism/core/appflow.py`: flow names, job config section, `AWS::AppFlow::Flow` resources rendered from the job
  config alone, notes, publish block reasons, local simulation, keys snapshot with the 5% guard, local run.
- `job_bundle`: adapter `appflow` (`ADAPTER_SINCE` 0.4.0, no fallback), split trigger `appflow_run`, template branch.
- `repo_link.DomainRepo.appflow_connections`; PR check `PRISM-DEPLOY-02` (`appflow_landing_bucket`).
- File reader: `IsDeleted` true is `op_type` D for `query_all`; Salesforce time fields left out of the record hash;
  Salesforce timestamp format parsed.
- UI: wizard, spec editor, "Import with AppFlow", AppFlow connections on repository links.

## Acceptance
- A1 (test) Spec rules: schedule spelling, incremental needs a schedule, existing flow needs name and prefix,
  filters name columns. Tests: `test_schedule_is_written_as_appflow_writes_it`,
  `test_appflow_rules_follow_what_appflow_can_do`, `test_filters_must_name_columns`.
- A2 (test) Import from the describe and the wizard draft a generated daily flow. Tests:
  `test_import_drafts_an_appflow_object_from_the_describe`, `test_wizard_draft_defaults_to_a_generated_daily_flow`.
- A3 (test) Publish renders the main, initial and keys flows, the split load, the flow-run rule, the job config
  section and notes. Test: `test_publish_generates_the_flow_and_the_split_load`.
- A4 (test) Publish is blocked without an AppFlow connection or with another engine; an older LUMEN pin keeps the
  adapter with a note. Tests: `test_without_an_appflow_connection_publish_is_blocked`,
  `test_another_engine_cannot_publish_an_appflow_object`,
  `test_an_older_lumen_keeps_appflow_and_says_which_release_it_needs`.
- A5 (test) On-demand full flows with filters, and existing flows. Tests: `test_on_demand_full_flow_with_filters`,
  `test_an_existing_flow_gets_only_the_load_and_its_rule`.
- A6 (test) The domain repository's PR check needs a landing bucket for AppFlow jobs. Test:
  `test_pr_check_needs_a_landing_bucket_for_appflow_jobs`.
- A7 (test) Local runs: executions load in order, `IsDeleted` only with `query_all`, keys snapshot closes, guard
  refuses, full extracts close missing keys, Bulk and Pub/Sub still do not run. Tests:
  `test_local_run_loads_simulated_executions_in_order`, `test_isdeleted_rows_are_deletes_only_with_query_all`,
  `test_a_keys_snapshot_that_would_close_too_many_is_refused`,
  `test_full_extracts_close_keys_missing_from_the_snapshot`, `test_bulk_and_pubsub_objects_still_do_not_run_locally`.
- A8 (ui) Through the API and the app: import with AppFlow, then Run now loads a sample. Test:
  `test_api_import_and_run`; Vitest `salesforce.test.tsx`, `sourceTypes.test.tsx`, `editor/appflow.test.tsx`,
  `domainRepos.test.tsx` (AppFlow connections).

## Decisions
- D112 in `docs/decisions.md`. No new dependencies.
