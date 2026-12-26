# Plan: one set of test cases that PRISM and the AWS jobs both pass

- Spec: `./spec.md` (approved 2026-12-26)
- Branch: `feature/prism-shared-cases` off `feature/prism-demo`

## Commits, in order
1. Intent, spec and plan
2. Failing tests (`tests/test_shared_cases.py`)
3. `case_rules`, `shared_cases`, the inputs and the `cases` command
4. The pack itself (`shared_cases/`), written by the command
5. Decision D229, `docs/shared-cases.md`, repo map
6. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- reviewer agent has no open findings
- verifier agent's test record has every acceptance line PASS, or NOT OBSERVED with the reason and who will check it
