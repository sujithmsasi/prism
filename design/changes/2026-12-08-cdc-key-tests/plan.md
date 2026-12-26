# Plan: CDC objects pass key_unique when their changes are sound

- Spec: `./spec.md` (approved 2026-12-08)
- Branch: `feature/prism-cdc-key-tests` off `feature/prism-demo`

## Commits, in order
1. Failing tests for A1 to A8 (`tests/test_cdc_key_tests.py`, `tests/test_spark_engine.py`,
   `web/src/editor/model.test.ts`), with the seeded CDC specs listing `key_unique`
2. Core: CDC staging check, datalake check in `run_file`, `duplicate_current_keys` on both engines, drafting check,
   editor note; D109
3. Review fixes: Spark counts a row without the flag as current, drafting compares what staging compares, pass
   messages, capped counts
4. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- reviewer agent has no open findings
- test record has every acceptance line PASS, or NOT OBSERVED with the reason
