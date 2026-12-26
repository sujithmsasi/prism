---
name: tests-and-verify
description: Use before saying any task is done. Tests first, the failing test committed first for bugs, and make verify run with its summary pasted; a check nobody saw run is NOT OBSERVED, never a pass.
---
# Tests first, then make verify, then report

## Rule
- Every change ships with tests: pytest for Python, Vitest for `web/`.
- **Bugs:** write a test that fails because of the bug, commit it alone, then commit the fix.
- Before saying done, run `make verify` (no make, e.g. Windows: `python scripts/verify.py`) and paste its summary
  block, from `PRISM verify summary` to `RESULT:`, into the reply or PR.
- `RESULT: PASS` is the only done state. `FAIL` means fix it. `INCOMPLETE` means a required check did not run:
  say which one and why; it is not done.
- Anything not run is **NOT OBSERVED**: skipped Spark tests, no gitleaks, no `.scrub-patterns`, a UI flow
  nobody clicked. Never write "passes" or "works" for something not observed.

## AI features (D166)
- A change to an AI prompt, a skill in `prism/core/model_skills/`, the model or what PRISM does with an AI answer
  runs `make eval-live` before and after, and the PR shows both summaries. `make verify` only runs the golden set
  with the stand-in AI, which proves the code paths, not the quality of the answers.
- A new AI feature, or a bug an AI answer caused, gets a golden case in `evals/golden/` (see `docs/ai-evals.md`).
- Never lower a case's `min_score` to get green; fix the prompt or the feature, or say why the case was wrong.

## Do
- Re-run only the failing tests while fixing; run the full `make verify` once at the end.
- For UI changes, let the verifier agent walk the spec's acceptance lines in the running app and write the test
  record (`design/templates/test-record.md`).
- Use synthetic data from `data/synthetic/` or `tmp_path`; tests never touch the real `warehouse/` or `landing/`.

## Do not
- Skip, delete or loosen a test to get green.
- Paste a summary from an earlier commit: the header shows the commit it ran on.
