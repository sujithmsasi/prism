# Test record: all 8 acceptance lines pass

- Spec: `./spec.md`
- Commit: 8194c71 on `feat/project-thread-akeo6f`. After it, only this record was added
- Where: Linux, Python 3.13.18, Node v22.24.0, local engine. PySpark was not installed
- Recorded by: the author of the change, 2026-12-24. The reviewer agent ran. Its blocking finding (a rule that cannot run
  crashed the tests on Spark) is fixed and has a test. The verifier agent did not run

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Run as `python scripts/verify.py`, with the Python tests on four workers.
```
PRISM verify summary: commit 8194c71, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2364 passed, 123 skipped, 4 warning [147s]
NOT OBSERVED  skipped python tests               123 skipped: 108 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             11 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [15s]
PASS          web tests                          502 passed [26s]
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
The app ran on a throwaway root with synthetic data, walked in Chromium. The model was a base model with 18 rules, of which
11 use columns that a later request took away. Screenshots are kept outside the repo.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | 11 rules said "the table has no column ..." with the names. `tests/test_modelling.py` |
| A2 | PASS | In the app: the box listed the 11 rules. With a worked example in the box: `web/src/pages/outdatedChecks.test.tsx` only |
| A3 | PASS | One click: 29 checks became 18, and the box was gone |
| A4 | PASS | Undo gave the 11 back. Changes made in between: `outdatedChecks.test.tsx` only |
| A5 | PASS | Saved and loaded again: the checks were gone, and 12 of 12 passed |
| A6 | PASS | Two rules and four worked examples were removed one by one |
| A7 | PASS | `tests/test_request_fixes.py`, with a stand-in AI |
| A8 | PASS | `tests/test_modelling.py` |

## Not observed, and who checks it
- Real Spark: PySpark is not installed here. The rule tests ran through the Spark class with a stand-in session -> owner, on a
  machine that has it
- Live AI and AWS tests: the packages are not installed here -> owner
- Personal patterns and secrets scan: no `.scrub-patterns` file and no gitleaks here -> owner, before the code is copied
