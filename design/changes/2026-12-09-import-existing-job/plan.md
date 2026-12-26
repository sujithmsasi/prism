# Plan: Import an existing job

- Spec: `./spec.md` (approved 2026-12-09)
- Branch: `feature/prism-import-job` off `feature/prism-model-steps` (PR 63)

## Commits, in order
1. Core and API: `legacy_import`, routes, fixture script, tests `tests/test_legacy_import.py`
2. UI: import page, route, Models page button; Vitest tests
3. Docs: D116, master-workflows status, repo map, this change folder
4. `make verify`, pull request

## Dependencies
PR 63 (multi-step models).

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
