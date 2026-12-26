# Plan: request builds read the real rows, and the engineer owns the build after the spec

- Spec: `./spec.md` (approved 2026-12-19)
- Branch: `feature/prism-request-engineer-handoff` off `feature/prism-demo`

## Commits, in order
1. Failing tests: Spark-only inputs, checks on sample rows
2. The fix in modelling, request_delivery, the request page (D164)
3. Tests and the engineer hand-off in change_requests, API and the request pages (D165)
4. Change folder, test record; `make verify`; pull request

## Done when
- `make verify` ends `RESULT: PASS`
