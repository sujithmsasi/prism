# Plan: CDC sample profiled at the source details step

- Spec: `./spec.md` (approved 2026-12-10)
- Branch: `feature/prism-qlik-sample-profile` off `feature/prism-demo`

## Commits, in order
1. Intent, spec, plan and decision D128
2. Suggestions without time stamps and `loaded_before` (core, API, pytest)
3. Profile on choose, Qlik column badges, loaded-before note, disabled reason (UI, Vitest)
4. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- the test record has every acceptance line PASS, or NOT OBSERVED with the reason
