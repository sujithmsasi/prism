# Plan: a change list for each datalake table that wants one

- Spec: `./spec.md` (approved 2026-12-22)
- Branch: `feature/prism-change-list` off `feature/prism-demo`

## Commits, in order
1. Intent, spec and plan
2. Spec field, table layout, local engine and its tests (A1 to A3, A5 to A8)
3. Spark engine and the comparison test (A4)
4. Reading the list, API, Query data, publish refusal (A10, A11)
5. Spec editor and Runs tab (A9)
6. Decision D186, `docs/change-list.md`, the `read: changes` text in `docs/master-workflows.md`, repo map
7. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- reviewer agent has no open findings
- verifier agent's test record has every acceptance line PASS, or NOT OBSERVED with the reason
