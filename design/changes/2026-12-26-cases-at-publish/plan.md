# Plan: publish says when the AWS runtime has not passed the shared test cases

- Spec: `./spec.md` (approved 2026-12-26)
- Branch: `feature/prism-cases-at-publish` off `feature/prism-shared-cases`

## Commits, in order
1. Intent, spec and plan
2. Failing tests (`tests/test_case_proof.py`)
3. `lumen_releases` keeps the passed cases; `case_proof`; the calls in `job_bundle`
4. Decision D230, docs, `config.example.yaml`, repo map
5. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- reviewer agent has no open findings
- verifier agent's test record has every acceptance line PASS, or NOT OBSERVED with the reason and who will check it
