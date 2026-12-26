# Plan: who may do each request step comes from directory groups

- Spec: `./spec.md` (approved 2026-12-20)
- Branch: `feature/prism-request-roles` off `feature/prism-request-one-review` (PR for D168)

## Commits, in order
1. Failing tests for roles, the mock directory, the Access page and Make it live
2. access.py, people and auth sources, role checks in change_requests, API, Access page, request page (D169)
3. Review fixes, test record; `make verify`; pull request

## Done when
- `make verify` ends `RESULT: PASS`
