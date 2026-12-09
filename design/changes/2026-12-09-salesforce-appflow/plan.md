# Plan: Salesforce through Amazon AppFlow

- Spec: `./spec.md` (approved 2026-12-09)
- Branch: `feature/prism-salesforce-appflow` off `feature/prism-demo`

## Commits, in order
1. Core: spec fields, `appflow` module, job bundle adapter and template, repository link field, PR check, reader
   deletes and hash, timestamp format, catalog local run; tests `tests/test_salesforce_appflow.py`
2. UI: wizard, spec editor, import option, AppFlow connections; Vitest tests
3. Docs: `docs/salesforce-appflow.md`, D111, cross-references, repo map, this change folder
4. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- reviewer agent has no open findings
- test record has every acceptance line PASS, or NOT OBSERVED with the reason
