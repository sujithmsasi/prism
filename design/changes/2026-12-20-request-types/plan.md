# Plan: a request's type sets its steps

- Spec: `./spec.md` (approved 2026-12-20)
- Branch: `feature/prism-request-types` off `feature/prism-request-roles` (PR for D169)

## Commits, in order
1. Failing tests for request types
2. Types in access, steps in change_requests, API, pages (D170), with the change folder
3. Review fixes, test record; `make verify`; pull request

## Done when
- `make verify` ends `RESULT: PASS`
