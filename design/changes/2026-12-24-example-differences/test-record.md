# Test record: all 7 acceptance lines pass

- Spec: `./spec.md`
- Commit: 608dd36 on `feature/prism-example-diff`. After it, only this record was added
- Where: Linux, Python 3.13.18, Node v22.24.0, local engine. PySpark was not installed
- Recorded by: the author of the change, 2026-12-24. The reviewer agent ran once. Its two blocking findings are fixed and have
  tests: rows are matched by the key first, and the message names the missing row. It did not read the fixes again. The
  verifier agent did not run

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Run as `python scripts/verify.py`, with the Python tests on four workers.
```
PRISM verify summary: commit 608dd36, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2380 passed, 126 skipped, 4 warning [179s]
NOT OBSERVED  skipped python tests               126 skipped: 111 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             11 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [20s]
PASS          web tests                          531 passed [33s]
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
The app ran on a throwaway root with synthetic data, walked in Chromium. The model has 59 columns. The example tests 2 of them
and asks for exactly 2 rows. The model gave 3.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | In the app: only the 2 columns showed, and the wrong value was marked |
| A2 | PASS | In the app: one "Missing row", and the message names its values |
| A3 | PASS | In the app: two rows marked "Extra row" |
| A4 | PASS | `tests/test_request_example_scope.py` |
| A5 | PASS | In the app: "Show all 59 columns", and back again |
| A6 | PASS | `web/src/components/exampleDiff.test.tsx` |
| A7 | PASS | `web/src/pages/requests.test.tsx`. Not walked in the app |

## Not observed, and who checks it
- Real Spark: PySpark is not installed here. Worked examples run on the local engine only, so nothing changes there -> owner
- Live AI: the agent gets the new message in Fix with agent. No AI connection here -> owner
- Personal patterns and secrets scan: no `.scrub-patterns` file and no gitleaks here -> owner, before the code is copied
