# Plan: a repeated column name shows in Build, on its row

- Spec: `./spec.md`
- Branch: `feature/prism-duplicate-column-names` off `feature/prism-demo`

## Commits, in order
1. The failing tests of the check
2. Core and API: `repeated_names`, `modelling.check`, the route
3. UI: the marks, the list and the jumps, with their tests
4. Intent, spec, plan, decision D221, repo map
5. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS`, summary pasted in the PR
- each acceptance line is PASS in the test record, or NOT OBSERVED with the reason
