# Plan: full-width pages, query tables by layer, Salesforce objects table

- Spec: `./spec.md` (approved 2026-12-10)
- Branch: `feature/prism-wide-layout` off `feature/prism-demo`

## Commits, in order
1. Intent, spec, plan and decision D126
2. Tests for A1 to A7 (`web/src/pages/wideLayout.test.tsx`; `web/src/pages/query.test.tsx` for the hidden empty table)
3. Full-width main area, Centered choice, `lib/persist.ts`, 3xl grid columns, left-aligned form pages
4. Query table browser: database picker, collapsible layers, hide tables without data, hide the list
5. Salesforce objects in PRISM as a table
6. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- reviewer agent has no open findings
- the test record has every acceptance line PASS, or NOT OBSERVED with the reason
