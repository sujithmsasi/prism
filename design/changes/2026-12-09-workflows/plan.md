# Plan: Workflows

- Spec: `./spec.md` (approved 2026-12-09)
- Branch: `feature/prism-workflows` off `feature/prism-import-job` (PR 64)

## Commits, in order
1. Core and API: `workflow_spec`, `conditions`, `workflows`, routes, example spec, tests `tests/test_workflows.py`
2. UI: Workflows list and page, route and sidebar item; Vitest tests
3. Docs: D117, master-workflows status, repo map, this change folder
4. `make verify`, pull request

## Dependencies
PR 63 (multi-step models) and PR 64 (import existing job, for the branch base only).

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
