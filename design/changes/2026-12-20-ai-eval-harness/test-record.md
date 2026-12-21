# Test record: AI eval harness

- Spec: `./spec.md`
- Branch: `feature/prism-eval-harness`

| # | Result | Evidence |
|---|---|---|
| A1 to A12 | PASS | `tests/test_evals.py` (20 tests) |
| A13 | PASS | `web/src/pages/aiUse.test.tsx`, "AI test runs (D166)" |
| A14 | PASS | `make verify` summary in the pull request |
| A15 | NOT OBSERVED | needs an AI key or a Bedrock role; this branch was built without one |
