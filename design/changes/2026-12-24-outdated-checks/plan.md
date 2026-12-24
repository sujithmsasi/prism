# Plan: checks that no longer fit the table

- Spec: `./spec.md` (draft; reviewed with the pull request)
- Branch: `feat/project-thread-akeo6f` off `feature/prism-demo`

## Commits, in order
1. Intent, spec and plan
2. The failing tests for A1, A7 and A8
3. `grounding.missing_columns`, the rule results and the build's note
4. The box, Undo and remove buttons in Verify, with Vitest (A2 to A6)
5. Decision D201
6. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- each acceptance line is PASS in the test record, or NOT OBSERVED with the reason
