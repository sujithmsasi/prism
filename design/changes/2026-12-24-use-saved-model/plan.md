# Plan: go on from a model a person fixed, without a new agent build

- Spec: `./spec.md`
- Branch: `feature/prism-use-saved-model` off `feature/prism-demo`

## Commits, in order
1. Intent, spec and plan
2. Failing tests (`tests/test_use_saved_model.py`)
3. Core and API
4. The model page and the request page, with their tests
5. D206, `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head
- the reviewer agent has no open findings
- the test record has every acceptance line PASS, or NOT OBSERVED with the reason
