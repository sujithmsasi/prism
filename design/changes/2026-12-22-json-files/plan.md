# Plan: load very large JSON files cheaply

- Spec: `./spec.md`
- Branch: `feature/prism-json-files` off `feature/prism-demo`

## Commits, in order
1. JSON paths, shared with the REST API source
2. Splitter, index, flatten and the synthetic export, with tests
3. Load into the object and its child tables on both engines, seeded example
4. Onboarding from a sample; child tables in query, models, rename, delete and publish checks
5. Screens: onboarding, spec editor, object page
6. D178, `docs/json-files.md`, repo map
7. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head
- every acceptance line is PASS in the test record, or NOT OBSERVED with the reason
