# Plan: a skill list with details, and eleven more skills

- Spec: `./spec.md` (draft; reviewed with the pull request)
- Branch: `feature/prism-model-skills` off `feature/prism-demo`

## Commits, in order
1. Intent, spec and plan
2. Skill fields, the eleven skills and `list_skills`, with tests (A1, A6 to A8, A10, A11)
3. The Skill list and its details on the page, with Vitest (A1 to A6, A9)
4. Decision D223, `analysis/repo-map.md` and `docs/plan.md`
5. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- each acceptance line is PASS in the test record, or NOT OBSERVED with the reason
