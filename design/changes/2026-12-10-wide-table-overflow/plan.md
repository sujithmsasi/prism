# Plan: wide tables stay inside the page

- Spec: `./spec.md` (approved 2026-12-10)
- Branch: `feature/prism-wide-table-overflow` off `feature/prism-demo`

## Commits, in order
1. Intent, spec, plan and decision D128
2. Failing guard test `web/src/layout.test.ts`
3. The fix: grid default, minmax tracks, DataTable cap, wrapping headers, query container layout
4. `make verify`, browser sweep, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS`; the browser sweep finds no spill; reviewer has no open findings
