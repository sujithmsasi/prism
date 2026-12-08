# Plan: Salesforce objects imported from a live connection

- Spec: `./spec.md` (approved 2026-12-08)
- Branch: `feature/prism-salesforce-connect` off `feature/prism-demo`

## Commits, in order
1. Connector: auth flows, REST session with token refresh, demo org, with tests
2. Core import, spec field, API, job config block, with tests
3. UI tab and wizard pointer, with Vitest
4. D110, docs, repo map, design files
5. `make verify`, test record, pull request

## Dependencies
`cryptography` as an optional extra, `salesforce-jwt`: JWT bearer sign-in signs an RS256 assertion with it. Decided 2026-12-08 to keep JWT optional, so the other flows need nothing new.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- test record has every acceptance line PASS, or NOT OBSERVED with the reason
