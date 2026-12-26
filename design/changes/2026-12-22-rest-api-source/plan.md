# Plan: REST API as its own source type

- Spec: `./spec.md` (approved 2026-12-22)
- Branch: `feature/prism-rest-api-source` off `feature/prism-demo`

## Commits, in order
1. `json_path`, with its tests
2. Shared HTTP call and watermarks, taken out of the Salesforce connector
3. Connector, spec fields and the demo API, with tests
4. Run now, onboarding, Try it and draft in core and the API, with tests
5. Screens, with tests
6. Decision D177, docs, repo map
7. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- reviewer agent has no open findings
- verifier agent's test record has every acceptance line PASS, or NOT OBSERVED with the reason and who will check it
