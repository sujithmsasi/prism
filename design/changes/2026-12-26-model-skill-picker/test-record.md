# Test record: 10 of 11 acceptance lines pass, and one passes in part

- Spec: `./spec.md`
- Commit: 33afdb7 on `feature/prism-model-skills`, with `feature/prism-demo` merged in. After it, only this record changed
- Where: Linux, Python 3.13.18, Node v22.24.0, local engine. PySpark and the AI packages were not installed
- Recorded by: the author of the change, 2026-12-26. A reviewer agent read the diff. Its two blocking findings and
  six smaller ones are fixed, and each has a test. The verifier agent did not run

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Run as `python scripts/verify.py`, with the Python tests on four workers.
```
PRISM verify summary: commit 33afdb7, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       3286 passed, 249 skipped, 6 warning [417s]
NOT OBSERVED  skipped python tests               249 skipped: 234 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [16s]
PASS          web tests                          668 passed [34s]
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
The app ran on a throwaway root with the seeded specs and synthetic data, walked in Chromium as the data engineer.
Screenshots are kept outside the repo. The walk was repeated after the merge of `feature/prism-demo`.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | New base model `failed_payment`: one "Skill" list, seven entries, "Conform and join" chosen. `tests/test_model_skills.py` has the order |
| A2 | PASS | "Stack similar sources" chosen: the four parts show its text. `skillPicker.test.tsx` |
| A3 | PASS | "Use this example" filled the box. "Generate requirements and SQL" then gave the rule-based suggestion. The test reads the skill and the text that the page sends |
| A4 | PASS | `skillPicker.test.tsx`: typed words stay, and the button is gone |
| A5 | PASS | New base model with one table, "Reconcile two sources" chosen: "This skill needs two tables or more. You chose one table." |
| A6 | PASS | Master model: six entries. Mart model: six entries. Each list had only skills of its layer |
| A7 | PASS | `tests/test_model_skills.py`, 16 files |
| A8 | PASS in part | The query of each new skill runs on DuckDB on the seeded rows, with a key without blanks and repeats, and no amount as a double. It turns into Spark SQL text. Blank match keys, a value that comes twice and the type of a share have tests of their own. Nothing ran on Spark |
| A9 | PASS | `skillPicker.test.tsx`: a model drafted with "Reconcile two sources" opens with it |
| A10 | PASS | `tests/test_model_skills.py`: the prompt of a request's spec lists the same five skills |
| A11 | PASS | `tests/test_model_skills.py` (the list and the API, 422 with the message) and `skillPicker.test.tsx` (the page shows it) |

## Also seen
- No error in the browser console during the walk.
- Without an AI connection the chosen skill changes nothing in the draft: the rule-based suggestion does not read skills.
- One full run of the Python tests on four workers stopped before any test ran. `tests/test_code_lists.py` names its
  cases after the bytes of an Excel file that it makes, and two workers made them in different seconds. The next run
  passed. This test is not part of this change.

## Not observed, and who checks it
- A real AI model with the eleven new skills. No AI connection was set up here, and the golden cases of the AI tests
  use the first skill of each layer -> owner, with `make eval-live` and one draft for each new skill on the page
- `make eval-live` before and after (D166). The instructions of the five earlier skills are the same text -> owner
- Spark tests, and the query of each new skill on Spark: PySpark is not installed here -> owner, on a machine that has it
- Personal patterns and secrets scan: no `.scrub-patterns` file and no gitleaks here -> owner, before the code is copied
- The light theme of the new list. The walk used the dark theme -> owner
