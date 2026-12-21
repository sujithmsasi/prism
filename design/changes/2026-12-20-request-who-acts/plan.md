# Plan: the right person builds a request and a different person reviews it

- Spec: `./spec.md` (approved 2026-12-20)
- Branch: `feature/prism-request-who-acts` off `feature/prism-demo`

## Commits, in order
1. Failing tests: who builds and who reviews a request, change check names
2. The fix in change_requests, request_delivery and the request page (D167), with the change folder
3. Review fixes, test record; `make verify`; pull request

## Done when
- `make verify` ends `RESULT: PASS`
