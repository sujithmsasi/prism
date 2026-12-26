# Plan: business glossary

- Spec: `./spec.md`
- Base: `feature/prism-demo`, after the column lineage pull request

## Commits, in order
1. Intent, spec and plan
2. Column rules, inheritance and terms with their tests (A1 to A6)
3. The Excel sheet with its tests (A9)
4. The agent drafts with their tests (A7, A8)
5. API and CLI
6. Glossary page, links and Vitest (A10 to A13)
7. Decision D195, guides, `analysis/repo-map.md`
8. `make verify`, test record, pull request

## Dependencies
None. The Excel file is written with the standard library.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- each acceptance line is PASS in the test record, or NOT OBSERVED with the reason
