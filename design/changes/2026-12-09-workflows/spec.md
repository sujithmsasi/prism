# Spec: Workflows (D117)

## Design
Design in `docs/master-workflows.md` ("Workflows", D94); what is built is D117.
- `prism/core/workflow_spec.py`: the spec (trigger, failure policy, publish, params, defaults, typed nodes).
- `prism/core/conditions.py`: the `when` language, parsed and checked, evaluated against params, calendar facts
  and earlier node results.
- `prism/core/workflows.py`: load and save drafts, publish, analysis (problems, derived dependencies, external
  inputs, order, levels), local run node by node with `prism-workflow-run/v1` records and start-from reruns.
- API: `/api/domains/{d}/workflows` list, preview, detail, save, publish, discard draft, run.
- UI: Workflows in the sidebar; list page; workflow page with graph, step palette, step forms, settings, YAML,
  Run now and run history.

## Acceptance
- A1 (test) Invalid workflows are refused with a field message (no kind, two kinds, params on a non-model node, branch without a case, bad names). Test: `test_invalid_workflows`.
- A2 (test) Conditions parse, are checked against known names and evaluate without `eval`. Test: `test_conditions_parse_check_and_evaluate`.
- A3 (test) Analysis finds the order, derived dependencies and problems; cycles are refused; external inputs are listed. Tests: `test_analyse_finds_order_derived_dependencies_and_problems`, `test_cycle_is_refused`, `test_external_inputs_are_listed`.
- A4 (test) The repository example is valid. Test: `test_repo_example_is_valid`.
- A5 (test) A local run follows the graph: month end chooses the notification, other days skip it, failures skip dependents by policy, waits wait, start-from reruns downstream only. Tests: `test_local_run_month_end`, `test_local_run_not_month_end_and_failure_policy`, `test_upstream_failure_skips_dependents`, `test_wait_node_and_rerun_from_node`.
- A6 (test) A save with problems is refused; the API lists, previews, saves, publishes and runs. Tests: `test_save_refuses_problems`, `test_api`.
- A7 (Vitest) The list shows trigger, steps and last run; the page draws derived and branch edges, edits and renames a step with its references, saves, runs and shows each step's result; a new workflow adds steps from the palette and cannot be saved with field errors. Tests in `web/src/pages/workflows.test.tsx`.
- A8 (app) In the running app, `card_activity_daily` runs for 2026-11-30 with the APS sample database: seven steps succeed and `tell_oncall` is skipped (condition false).
