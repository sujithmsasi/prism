# Test record: a saved model goes on in its request, 15 of 15 lines pass

- Spec: `./spec.md`
- Commit: 9dac1dd on `feature/prism-use-saved-model`. After it, the decision number changed from D206 to D207 in comments and
  documents, and this record was added
- Where: Linux, Python 3.13.18, Node v22.24.0, local engine. PySpark was not installed
- Recorded by: the author of the change, 2026-12-24. The reviewer agent ran once. Its three blocking findings and seven other
  findings are fixed. It did not read the fixes again. The verifier agent did not run

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Run as `python scripts/verify.py`, with the Python tests on four workers.
```
PRISM verify summary: commit 9dac1dd, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2405 passed, 126 skipped, 4 warning [169s]
NOT OBSERVED  skipped python tests               126 skipped: 111 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             12 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [18s]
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

Again after the end of day check (D204) and the agent's rewrite of old checks (D202) came in. The app was not walked again
after that.
```
PRISM verify summary: commit bca9852, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2478 passed, 127 skipped, 4 warning [191s]
NOT OBSERVED  skipped python tests               127 skipped: 112 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             13 golden cases, score 1.00 [4s]
PASS          web build (type check + bundle)     [18s]
PASS          web tests                          557 passed [32s]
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
The app ran on a throwaway root with synthetic data, walked in Chromium. A stand-in gave the AI's answers.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | In the app: SQL edited and saved, button pressed, REQ-1 opened with the new column. The only calls were the save and `use-model` |
| A2 | PASS | In the app at Verify: the notice showed, and the checks ran on the edited model |
| A3 | PASS | In the app: the button was off while the SQL was not saved, and the page said to save first |
| A4 | PASS | In the app: F90 closed with the reason, F91 stayed open. Also `tests/test_use_saved_model.py` |
| A5 | PASS | `test_a_point_no_changed_line_is_about_stays_open` |
| A6 | PASS | `test_with_no_ai_answer_every_agent_point_stays_open_and_refresh_asks_again_later` |
| A7 | PASS | `test_a_queued_change_the_edit_already_made_leaves_the_queue` |
| A8 | PASS | `test_a_closed_point_can_be_opened_again_and_the_reviewer_sees_it` |
| A9 | PASS | In the app at Build: the question showed, and Keep my model sent nothing. For a new plan: `requests.test.tsx` |
| A10 | PASS | In the app: the agent changed the SQL, and Bring it back returned the person's SQL. A second build: `tests/test_use_saved_model.py` |
| A11 | PASS | In the app: "The AI gave no answer that PRISM could use, so the SQL was not changed", with the limit that was passed |
| A12 | PASS | In the app: Refresh and Mark build ready say that no agent build runs. Only the agent build says that the agent builds |
| A13 | PASS | `test_only_the_named_engineer_refreshes`, `test_only_the_named_engineer_takes_an_edit_in_at_verify` |
| A14 | PASS | `test_a_confirmed_line_does_not_hide_the_edit` |
| A15 | PASS | `test_a_model_fixed_by_hand_after_a_failed_build_is_seen` and `requests.test.tsx`. Not walked in the app |

## Also seen
- After an agent build, the model page could open with the older model that the browser remembered. A save there would put the
  older model back. Fixed here, with a failing test first.
- No errors in the browser console.

## Not observed, and who checks it
- Live AI: no AI connection here. The new eval case `points-card-transaction` ran only with the stand-in AI. Run
  `make eval-live EVAL_ARGS="--case points-card-transaction"`, then set its floor -> owner
- Real Spark: PySpark is not installed here -> owner
