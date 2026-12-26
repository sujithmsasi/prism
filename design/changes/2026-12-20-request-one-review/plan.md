# Plan: the agent's review is done once, and simple fixes are made at once

- Spec: `./spec.md` (approved 2026-12-20)
- Branch: `feature/prism-request-one-review` off `feature/prism-request-who-acts` (PR for D167)

## Commits, in order
1. Failing tests for the one review pass
2. Review in Build, direct setting fixes, Use all suggestions, the page (D168), with the change folder
3. Review fixes, test record; `make verify`; pull request

## Done when
- `make verify` ends `RESULT: PASS`
