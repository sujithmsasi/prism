# Test record: all 13 acceptance lines pass

- Spec: `./spec.md`
- Commit: 29200cf on `feature/prism-glossary`. After it, only this record changed
- Where: Linux (Ubuntu 24.04), Python 3.13.18, Node v22.24.0; local engine and Spark (PySpark 4.1.4)
- Recorded by: the author of the change, 2026-12-23. The reviewer agent ran on the code before that commit, and its 11
  findings on the code are fixed. The verifier agent did not run

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Run as `python scripts/verify.py`, with PySpark and Java, so the Spark tests ran too.
```
PRISM verify summary: commit 29200cf, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                        2245 passed, 15 skipped, 1 warning [1112s]
NOT OBSERVED  skipped python tests                15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)              11 golden cases, score 1.00 [4s]
PASS          web dependencies (missing: npm ci)   [6s]
PASS          web build (type check + bundle)      [28s]
PASS          web tests                           476 passed [40s]
PASS          line endings
NOT OBSERVED  scrub: secrets                      gitleaks is not installed: https://github.com/gitleaks/gitleaks
NOT OBSERVED  scrub: personal patterns            no .scrub-patterns file (or only blank lines): add your personal details, one per line
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
------------------------------------------------------------------------
RESULT: PASS (3 not observed)
```

## Acceptance lines
The app ran on a throwaway root with synthetic data and a stand-in AI, walked in Chromium. Screenshots are kept outside
the repo.

| # | Status | Evidence |
|---|---|---|
| A1 to A6 | PASS | `tests/test_glossary.py`, part of the run above |
| A7, A8 | PASS | `tests/test_glossary_agent.py`, part of the run above |
| A9 | PASS | `tests/test_glossary_sheet.py`. The sheet from the app also opened in LibreOffice and openpyxl: 16 headings, one row for each of the 14 columns of `merchant_activity`, and a second tab |
| A10 | PASS | Glossary lists the seeded tables with the number of columns to check |
| A11 | PASS | `merchant_account` of `onetimetransaction` marked as a CDE, Tier 1. `merchant_activity` shows "CDE, Tier 1, From onetimetransaction.merchant_account" |
| A12 | PASS | Accept on `total_signed_amount`: the "Agent draft" notes go, and only "Choose the criticality level" is left |
| A13 | PASS | "Refund Flag" gives the rule on the last word and offers "Refund Indicator" |

## Also seen
- No error on the page and no failed request during the walk.

## Not observed, and who checks it
- Drafts from a real AI: the walk and the golden case used a stand-in -> owner, with `make eval-live EVAL_ARGS="--feature glossary"`, before the floor of the case is set
- The sheet in Microsoft Excel, and its upload to the data catalogue -> data governance, with the first real sheet
- Live AI and AWS tests: the packages are not installed here -> owner, on a machine that has them
- Personal patterns and secrets scan: no `.scrub-patterns` file and no gitleaks here -> owner, before the code is copied
