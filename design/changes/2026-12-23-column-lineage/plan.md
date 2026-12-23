# Plan: column lineage

- Spec: `./spec.md` (draft; reviewed with the pull request)
- Branch: `feat/project-thread-pz0o2l` off `feature/prism-demo`

## Commits, in order
1. Intent, spec and plan
2. `sql_lineage` with its tests (A2, A4)
3. `lineage`, the API, the CLI and their tests (A1 to A5, A9)
4. Lineage page, links and the list in the spec editor, with Vitest (A6 to A8, A10)
5. Decision D193, `docs/lineage-and-test-data.md`, `analysis/repo-map.md`
6. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- each acceptance line is PASS in the test record, or NOT OBSERVED with the reason
