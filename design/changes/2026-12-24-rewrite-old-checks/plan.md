# Plan: the agent rewrites old checks for the new columns

- Spec: `./spec.md` (draft; reviewed with the pull request)
- Branch: `feat/project-thread-akeo6f` off `feature/prism-demo`

## Commits, in order
1. Intent, spec and plan
2. The failing tests for A1 to A6, A8 and A9
3. `prism/core/check_rewrite.py`, the route and the AI use labels
4. The golden case
5. The button, the before and after list, and Undo, with Vitest (A1, A6 to A9)
6. Decision D202 and `analysis/repo-map.md`
7. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- each acceptance line is PASS in the test record, or NOT OBSERVED with the reason
