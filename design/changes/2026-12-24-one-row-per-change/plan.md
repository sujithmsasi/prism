# Plan: read each asked change on its own row

- Spec: `./spec.md` (draft; reviewed with the pull request)
- Branch: `feature/prism-asked-changes` off `feature/prism-demo`

## Commits, in order
1. Intent, spec and plan, with the failing tests
2. Core and page: one row for each asked change, the true reason, the higher limit. Decision D208
3. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- each acceptance line is PASS in the test record, or NOT OBSERVED with the reason
