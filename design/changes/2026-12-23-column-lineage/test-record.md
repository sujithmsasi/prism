# Test record: all 10 acceptance lines pass

- Spec: `./spec.md`
- Commit: 0006d75 on `feat/project-thread-pz0o2l`. After it, only this record changed
- Where: Linux (Ubuntu 24.04), Python 3.13.18, Node v22.24.0; local engine and Spark (PySpark 4.1.4)
- Recorded by: the author of the change, 2026-12-23. The reviewer agent ran and its findings
  on wrong lineage are fixed. The verifier agent did not run

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Run as `python scripts/verify.py`, with PySpark and Java, so the Spark tests ran too.
```
PRISM verify summary: commit 0006d75, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2059 passed, 15 skipped, 1 warning [1027s]
NOT OBSERVED  skipped python tests               15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             10 golden cases, score 1.00 [5s]
PASS          web build (type check + bundle)     [31s]
PASS          web tests                          463 passed [39s]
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
The app ran on a throwaway root with synthetic data, walked in Chromium. Screenshots are kept outside the repo. The walk
was on commit 9e6e64a. The fixes after it changed how rare SQL is followed, and no seeded model uses that SQL.

| # | Status | Evidence |
|---|---|---|
| A1 to A5 | PASS | `tests/test_sql_lineage.py` and `tests/test_lineage.py`, part of the run above |
| A6 | PASS | Lineage shows datalake, base and master with lines between the tables. `1-domain-map.png` |
| A7 | PASS | `merchant_activity`, then `total_signed_amount`: the path starts at `aps.onetimetransaction`, with the SQL of the steps `txn_signed` and `merchant_totals`. `2-table.png`, `3-column.png` |
| A8 | PASS | `amount` removed in the spec editor: "card_transaction uses it in signed_amount", "merchant_activity uses it in total_signed_amount, eur_amount, usd_amount, gbp_amount". `4-warning-in-spec-editor.png` |
| A9 | PASS | Both exports answered 200 in the app. The CSV has one line for each pair of columns. The command line and the row rules in the JSON are checked in `tests/test_lineage.py` |
| A10 | PASS | "Show columns PRISM adds (4)" is not ticked on `merchant_activity`, and the four columns are hidden. `web/src/pages/lineage.test.tsx` ticks it |

## Also seen
- No error on the page during the walk.
- On the domain map, a line that skips a layer passes behind the boxes of that layer.

## Not observed, and who checks it
- Live AI and AWS tests: the packages are not installed here -> owner, on a machine that has them
- Personal patterns and secrets scan: no `.scrub-patterns` file and no gitleaks here -> owner, before the code is copied
