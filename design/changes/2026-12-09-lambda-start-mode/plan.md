# Plan: Lambda start mode per object

- Spec: `./spec.md` (approved 2026-12-09)
- Branch: `feature/prism-lambda-start-mode` off `feature/prism-demo`

## Commits, in order
1. Core: `job_start`, split job config and template by start mode, `AlertTopicArn`, deploy files, check, tests
2. API and UI: `job-start` endpoints, Starts row, Vitest
3. Decision D113, docs, `config.example.yaml`
4. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- reviewer agent has no open findings
- verifier agent's test record has every acceptance line PASS, or NOT OBSERVED with the reason
