# Plan: Import from AWS Glue or a linked repository

- Spec: `./spec.md` (approved 2026-12-09)
- Branch: `feature/prism-import-sources` off `feature/prism-demo`

## Commits, in order
1. Failing tests for the importer gaps (fixture `tests/fixtures/legacy/customer_profile_master_job.py`)
2. Importer fixes in `legacy_import`
3. Sources: `import_sources`, routes, Import page tabs, optional `aws` extra; tests
4. Docs: D118, master-workflows status, repo map, this change folder
5. `make verify`, pull request

## Dependencies
D116 (Import existing job), D84/D86 (repositories linked on the domain), D88 (AWS profiles in Settings).

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
