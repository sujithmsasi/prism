# Plan: Glue 6.1 and Graviton workers on new repository links

- Spec: `./spec.md` (approved 2026-12-10)
- Branch: `feature/prism-glue-61` off `feature/prism-demo`

## Commits, in order
1. Intent, spec, plan
2. Tests for A1 to A10 (`tests/test_glue_61.py`, `web/src/pages/domainRepos.test.tsx`)
3. Core: link defaults, worker types, publish notes; existing tests that assumed 5.1 updated
4. UI: link editor defaults and the Glue workers choice
5. Decision D135, docs (`domain-repo-publish.md`, `runtime-and-run-groups.md`, `engine-choice-and-athena-steps.md`)
6. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- reviewer agent has no open findings
- the test record has every acceptance line PASS, or NOT OBSERVED with the reason
