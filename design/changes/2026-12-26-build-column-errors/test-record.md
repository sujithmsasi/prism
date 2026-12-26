# Test record: a repeated column name shows in Build, on its row

- Spec: `./spec.md`
- Commit: 2d2f83d on `feature/prism-duplicate-column-names` (only this record was added after it)
- Where: Linux, Python 3.13.18, Node v22.24.0; local engine
- Recorded on: 2026-12-26

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
```
PRISM verify summary: commit 2d2f83d, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       3229 passed, 249 skipped, 6 warning [1489s]
NOT OBSERVED  skipped python tests               249 skipped: 234 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [4s]
PASS          web build (type check + bundle)     [20s]
PASS          web tests                          658 passed [44s]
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
Walked in the running app (`python -m prism serve`, a browser driven by a script) on a draft base model `test_entity`
with 65 target columns from three inputs. Column 40 got the name of column 3, and column 58 the name of column 10.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | Build showed "4 columns need another name". Rows 3, 10, 40 and 58 were red, each with "Column n has the same name. Give each column its own name." Also `modelCheck.test.tsx` |
| A2 | PASS | "Show the next one" pressed three times: the cursor went to row 3, then 10, then 40, each in view |
| A3 | PASS | `modelCheck.test.tsx`: from the SQL tab, "Show column 3" opens the Visual tab with the cursor in that name. In the app the list showed four lines, each with Show |
| A4 | PASS | Verify said "Each target column needs its own name. Used more than once: psp_reference (columns 3 and 40), gross_currency (columns 10 and 58)". "Show in Build" put the cursor in row 3 |
| A5 | PASS | Both names corrected: the list and the red marks went away |
| A6 | PASS | `tests/test_model_check.py::test_a_wrong_name_and_a_repeated_name_show_together` |
| A7 | PASS | `tests/test_model_check.py::test_a_good_model_passes_the_check_and_nothing_is_built` |
| A8 | PASS | `tests/test_model_check.py::test_the_check_shows_other_faults_of_the_model_too`, and the same in `modelCheck.test.tsx` |

## Also seen
- No error in the browser console during the walk.
- A first try of "Show the next one" stayed on the same row in a real browser, because a click takes the cursor out of the
  table. The table now remembers the last row. The test was changed to show this.

## Not observed, and who checks it
- The dark theme, and the Windows laptop -> the owner, after pulling the branch
- Spark tests (PySpark is not installed here). This change does not touch an engine.
