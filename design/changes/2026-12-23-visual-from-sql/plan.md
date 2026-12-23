# Plan: the Visual tab reads the SQL

- Spec: `./spec.md` (draft; reviewed with the pull request)
- Branch: `feat/project-thread-akeo6f` off `feature/prism-demo`

## Commits, in order
1. Intent, spec and plan
2. `sql_view`, `modelling.sql_parts`, `sql_text`, the kept build and the API, with tests (A2, A4 to A7, A10)
3. Visual tab, diagram and "Bring it back", with Vitest (A1, A3 to A10)
4. Decision D197 and `analysis/repo-map.md`
5. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- each acceptance line is PASS in the test record, or NOT OBSERVED with the reason
