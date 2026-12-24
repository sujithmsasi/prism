# Plan: see at once what is wrong in a failed worked example

- Spec: `./spec.md` (draft; reviewed with the pull request)
- Branch: `feature/prism-example-diff` off `feature/prism-demo`

## Commits, in order
1. Intent, spec and plan, with the failing tests
2. Core: pair the rows. Page: one table for the model page and requests. Decision D203
3. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- each acceptance line is PASS in the test record, or NOT OBSERVED with the reason
