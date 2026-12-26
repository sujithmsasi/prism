# Plan: times in a file are right, and the next file is found

- Spec: `./spec.md`
- Branch: `feature/prism-file-time-zones` off `feature/prism-demo`

## Commits, in order
1. Intent, spec and plan, with the failing tests
2. Core: zone codes, the link in the draft, the change label, file names. Decision D220
3. UI: the time zone choice and the note
4. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS`, summary pasted in the PR
- each acceptance line is PASS in the test record, or NOT OBSERVED with the reason
