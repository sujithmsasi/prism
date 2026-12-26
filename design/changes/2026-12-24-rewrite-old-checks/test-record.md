# Test record: all 15 acceptance lines pass, with a stand-in AI

- Spec: `./spec.md`
- Commit: 325fa3e on `feat/project-thread-akeo6f`, with D203 of `feature/prism-demo` merged in. After it, only this record
  was changed
- Where: Linux, Python 3.13.18, Node v22.24.0, local engine. PySpark was not installed
- Recorded by: the author of the change, 2026-12-24. The reviewer agent ran once. Its findings on weak rewrites, hidden values,
  removals and Undo are fixed and have tests. It did not read the fixes again, nor A13 to A15. The verifier agent did not run

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Run as `python scripts/verify.py`, with the Python tests on four workers.
```
PRISM verify summary: commit 325fa3e, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2398 passed, 126 skipped, 4 warning [162s]
NOT OBSERVED  skipped python tests               126 skipped: 111 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             12 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [17s]
PASS          web tests                          540 passed [32s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed: https://github.com/gitleaks/gitleaks
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file (or only blank lines): add your personal details, one per line
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
------------------------------------------------------------------------
RESULT: PASS (3 not observed)
```

## Acceptance lines
The app ran on a throwaway root with synthetic data, walked in Chromium, at commit 0dd898c (before the merge of
`feature/prism-demo`). The model was a base model with 14 old checks: 11 rules and 3 worked examples. A stand-in AI gave
answers that were written by hand. "Tests" below are `tests/test_check_rewrite.py` and `web/src/pages/rewriteChecks.test.tsx`.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | In the app: 14 old checks went out, 4 came back as new checks and 10 as removals, each with a reason |
| A2 | PASS | Tests |
| A3 | PASS | Tests: a wrong name, no answer for a column, a rule that is always true, a side compared with itself |
| A4 | PASS | Tests |
| A5 | PASS | Tests. In the app, the 3 worked examples came back as removals only |
| A6 | PASS | In the app: a rule that lost three columns named them, was marked low and was not ticked |
| A7 | PASS | In the app: 1 rewritten and 10 removed left 3 old checks. Undo gave 14 again. Used again and saved: the draft had them |
| A8 | PASS | Tests |
| A9 | PASS | Tests |
| A10 | PASS | In the app: only the one rewrite with nothing but a new name was ticked. Three others were not |
| A11 | PASS | Tests |
| A12 | PASS | Tests. In the app: one rewrite repeated another, and became a removal that names it |
| A13 | PASS | In the app, at 325fa3e, with an AI that takes 5 seconds: only "View output data", "View SQL" and "Show all columns" stayed on. The rest came back with the answer. A failed call: `rewriteChecks.test.tsx` |
| A14 | PASS | In the app: Next and Back, and the suggestions were still there. The ticks: `rewriteChecks.test.tsx` |
| A15 | PASS | In the app: the lines stood above the table, with what the example tests |

## Not observed, and who checks it
- Live AI: no AI connection here. How good real answers are is not known -> owner: press the button once, and run `make eval-live`
- Real Spark: PySpark is not installed here -> owner, on a machine that has it
- Personal patterns and secrets scan: no `.scrub-patterns` file and no gitleaks here -> owner, before the code is copied
