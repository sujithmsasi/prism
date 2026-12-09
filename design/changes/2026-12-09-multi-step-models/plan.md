# Plan: Multi-step models

- Spec: `./spec.md` (approved 2026-12-09)
- Branch: `feature/prism-model-steps` off `feature/prism-demo`

## Commits, in order
1. Core: spec, step compiler, parameters, per-step preview, declared load; example master; tests `tests/test_model_steps.py`
2. UI: Steps tab, parameters, load form; Vitest tests
3. Docs: D115, `docs/master-workflows.md` status, repo map, this change folder
4. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- test record has every acceptance line PASS, or NOT OBSERVED with the reason
