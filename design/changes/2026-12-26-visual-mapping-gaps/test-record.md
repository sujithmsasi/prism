# Test record: a model with joins and totals is built on the Visual tab alone

- Spec: `./spec.md`
- Where: Linux, Python 3.13.18, Node v22.24.0; local engine; Chromium for the lines in the app
- Recorded on: 2026-12-26

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS. Each part adds its lines when its pull request is made.

## Part 1. Totals for each group (D223)
Commit: da53521 on `feature/prism-visual-totals` (only this record was added after it).

```
PRISM verify summary: commit da53521, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       3239 passed, 249 skipped, 10 warning [312s]
NOT OBSERVED  skipped python tests               249 skipped: 234 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [2s]
PASS          web build (type check + bundle)     [12s]
PASS          web tests                          657 passed [27s]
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

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `tests/test_visual_totals.py::test_a_total_groups_by_the_other_columns`; the page gives the same text in `web/src/pages/visualTotals.test.tsx` |
| A2 | PASS | `tests/test_visual_totals.py::test_verify_gives_one_row_for_each_group_and_the_totals_add_up` |
| A3 | PASS | `tests/test_visual_totals.py::test_a_total_typed_into_a_plain_column_is_named_in_plain_words`. Also in the app: Verify showed the message and no engine error |
| A4 | PASS | `web/src/pages/visualTotals.test.tsx`. Also in the app, built from f433b99: the APS sample tables and the synthetic settlement file, three inputs, two joins, the filter `transaction_type = 'sale'`, two grouped columns and four totals. The key button set the key. Verify gave 9 rows and 3 of 3 tests passed |

Also seen: the Total box was too narrow for its longest choice in the first try. It is wider now.

## Part 2. Tick list to choose columns (D224)
Commit: f3d8cbd on `feature/prism-visual-column-ticks` (only this record was added after it).

```
PRISM verify summary: commit f3d8cbd, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       3239 passed, 249 skipped, 10 warning [270s]
NOT OBSERVED  skipped python tests               249 skipped: 234 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [2s]
PASS          web build (type check + bundle)     [12s]
PASS          web tests                          662 passed [31s]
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

| # | Status | Evidence |
|---|---|---|
| A5 | PASS | `web/src/pages/columnTicks.test.tsx`. Also in the app, built from fadcbe3: the suggestion mapped 38 of 43 columns. "None" on each of the three inputs left 0. Five ticks gave 5 target columns, and Verify gave 40 rows with 3 of 3 tests passed. The two later fixes (a key column from a code list, columns of an input that is no longer joined) were seen in the tests only |

## Part 3. Joins with a fixed value or another sign (D225)
Commit: 1a2904a on `feature/prism-visual-join-conditions` (only this record was added after it).

```
PRISM verify summary: commit 1a2904a, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       3261 passed, 249 skipped, 10 warning [292s]
NOT OBSERVED  skipped python tests               249 skipped: 234 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [2s]
PASS          web build (type check + bundle)     [13s]
PASS          web tests                          671 passed [40s]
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

| # | Status | Evidence |
|---|---|---|
| A6 | PASS | `tests/test_join_conditions.py`: a join with a fixed value and one with `>=` compile, run on the local engine and give the right rows. The check on Spark did not run |
| A7 | PASS | `web/src/pages/joinConditions.test.tsx`. Also in the app: a pair `'visa' = card.card_scheme` on the join of card, and a pair `txn.transaction_ts <= stl.creation_ts` on the join of stl. Verify gave 40 rows, 3 of 3 tests passed, and the note "32 of 40 rows have no match in card". A new primary input that turns a sign round or moves a fixed value was seen in the tests only |

## Part 4. The flow picture (D226)
Commit: 8b77425 on `feature/prism-visual-flow` (only this record was added after it).

```
PRISM verify summary: commit 8b77425, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       3261 passed, 249 skipped, 10 warning [307s]
NOT OBSERVED  skipped python tests               249 skipped: 234 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [2s]
PASS          web build (type check + bundle)     [11s]
PASS          web tests                          689 passed [26s]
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

| # | Status | Evidence |
|---|---|---|
| A8 | PASS | `web/src/components/sqlFlow.test.tsx`. Also in the app, in Chromium: the box of card read "on txn.pan_id = card.pan_id", and the box of stl named both of its join columns. The names `onetimetransaction` and `adyen_settlement_detail` showed in full. The box of the result was moved with the mouse, and "Put the boxes back" showed |
| A9 | PASS | `sqlFlow.test.tsx`. Also in the app, with a real mouse: a line pulled from the dot of txn to card made the join. A click on the dot and then on stl joined stl, and the page said that stl is joined on 2 of its 5 key columns. The end of a line on a dot, and the join from the keyboard, were seen in the tests only |

## Part 5. A large box for a worked-out column (D227)
Commit: e4dca73 on `feature/prism-visual-formula-box` (only this record was added after it).

```
PRISM verify summary: commit e4dca73, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       3261 passed, 249 skipped, 10 warning [301s]
NOT OBSERVED  skipped python tests               249 skipped: 234 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [2s]
PASS          web build (type check + bundle)     [13s]
PASS          web tests                          703 passed [44s]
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

| # | Status | Evidence |
|---|---|---|
| A10 | PASS | `web/src/pages/formulaBox.test.tsx`. Also in the app, in Chromium: "If and else" was clicked and a condition typed. The box said "Still to fill: value, other_value", and "Use this formula" was closed. Tab went to each open place. The column got `CASE WHEN stl.psp_reference IS NOT NULL THEN 'settled' ELSE 'not settled' END`. A second column got `COALESCE(stl.net_credit, 0)` from a pattern and a click on a column. Verify ran both on the local engine. The run of the patterns on Spark was not seen |

## Part 6. Small fixes (D228)
Commit: 924a715 on `feature/prism-visual-small-fixes` (only this record was added after it). It has the base branch
with the Inputs step of D222 merged in. The run in the app below was on 01e5b6f, before that merge, and again after it.

```
PRISM verify summary: commit 924a715, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       3285 passed, 249 skipped, 10 warning [385s]
NOT OBSERVED  skipped python tests               249 skipped: 234 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [2s]
PASS          web build (type check + bundle)     [12s]
PASS          web tests                          715 passed [27s]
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

| # | Status | Evidence |
|---|---|---|
| A11 | PASS | `tests/test_visual_small_fixes.py`. Also in the app, in Chromium, on the local engine: the note read "32 of 40 rows find no match in stl". With a filter on txn it read 24 of 30. With a filter on card, which takes out every row without a match, no note showed |
| A12 | PASS | `tests/test_visual_small_fixes.py` and `web/src/pages/visualSmallFixes.test.tsx`. Also in the app: the short name of an input of a model written in SQL was changed. The SQL read the new name, a comment in the SQL was not touched, and the page said "The SQL of the model now reads pay where it read txn." A model in steps was seen in the tests only |
| A13 | PASS | `visualSmallFixes.test.tsx`. Also in the app: the Steps tab of a new model with inputs said "No step yet. Choose the kind of the first step, and add it.", and no step of SQL showed |

Also seen in the app on this commit: the first short names of the inputs were `onetimetransaction`, `paninfo` and `asd`.
The line that is being pulled in the flow picture is straight and shows over the boxes (D226, `sqlFlow.test.tsx`).
The whole model of the trial was built on the Visual tab only: two joins from the flow picture, a filter, two ticked
columns, a count, two sums and a formula from the large box. Verify gave 9 rows, 3 of 3 tests passed, and the note
read "3 of 30 rows find no match in stl".

## Not observed, and who checks it
- The Spark tests, and a grouped mapping run on Spark -> data engineer, on a machine with PySpark. Only the compiled Spark
  SQL was checked here.
- Whether the model runner of LUMEN accepts a spec file with `total` -> LUMEN team (OQ1 of the intent).
