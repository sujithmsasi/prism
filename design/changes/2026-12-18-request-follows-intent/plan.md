# Plan: a request follows the reviewer's corrections and today's catalog

- Spec: `./spec.md` (approved 2026-12-18)
- Branch: `feature/prism-request-intent-catalog` off `feature/prism-demo`

## Commits, in order
1. Failing tests: steward's title and name, catalog looked at again, one flag per open question, rebuild
2. The fix in request_agent and change_requests; intent template Model line
3. Catalog card (core, API) and clickable names in the request page, with tests
4. D160, change folder, test record; `make verify`; pull request

## Done when
- `make verify` ends `RESULT: PASS`
