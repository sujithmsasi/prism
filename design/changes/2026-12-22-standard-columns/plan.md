# Plan: standard columns, and columns that stay in staging only

- Spec: `./spec.md` (approved 2026-12-22)
- Branch: `feature/prism-datalake-columns` off `feature/prism-demo`

## Commits, in order
1. A failing test for values lost when a version is closed, then the fix
2. The list, both engines, the flag, models, queries and publish, with tests
3. Settings > Standards and the box in the spec editor, with tests
4. The refusal for run groups and members on an older release, with tests
5. Decision D182, skills, docs, repo map
6. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- reviewer agent has no open findings
- the test record has every acceptance line PASS, or NOT OBSERVED with the reason and who will check it
