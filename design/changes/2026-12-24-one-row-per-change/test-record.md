# Test record: all 8 acceptance lines pass

- Spec: `./spec.md`
- Commit: 7d8af58 on `feature/prism-asked-changes`. After it, only this record was added
- Where: Linux, Python 3.13.18, Node v22.24.0, local engine. PySpark was not installed
- Recorded by: the author of the change, 2026-12-24. The reviewer agent ran once. Its three blocking findings and the other
  points are fixed, and the bugs among them have tests. It did not read the fixes again. The verifier agent did not run

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Run as `python scripts/verify.py`, with the Python tests on four workers.
```
PRISM verify summary: commit 7d8af58, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2501 passed, 127 skipped, 4 warning [178s]
NOT OBSERVED  skipped python tests               127 skipped: 112 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [18s]
PASS          web tests                          563 passed [33s]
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
The app ran on a throwaway root with synthetic data, walked in Chromium. A stand-in AI gave the "too long" error.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | In the app: four queued changes sent, four rows with number, problem, fix and "Not made" |
| A2 | PASS | In the app: build.md has the same four rows |
| A3 | PASS | In the app: a request and a build.md with the old block showed four rows each. Both files had the same checksum after |
| A4 | PASS | `tests/test_asked_changes.py` |
| A5 | PASS | `tests/test_asked_changes.py`, with a stand-in AI answer |
| A6 | PASS | In the app: the page gave the reason. `web/src/pages/requests.test.tsx` has the case of a first draft |
| A7 | PASS | `tests/test_asked_changes.py`. Not walked in the app |
| A8 | PASS | `tests/test_ai_limits.py` |

## Not observed, and who checks it
- Live AI: whether the agent starts each answer with the number of the point. No AI connection here. Run
  `make eval-live EVAL_ARGS="--case fix-three-points"`, then set the floor of the case -> owner
- Real Spark: PySpark is not installed here. Nothing in the engines changed -> owner
- Personal patterns and secrets scan: no `.scrub-patterns` file and no gitleaks here -> owner, before the code is copied
