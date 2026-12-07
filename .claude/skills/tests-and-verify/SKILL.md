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

## Do
- Re-run only the failing tests while fixing; run the full `make verify` once at the end.
- For UI changes, let the verifier agent walk the spec's acceptance lines in the running app and write the test
  record (`design/templates/test-record.md`).
- Use synthetic data from `data/synthetic/` or `tmp_path`; tests never touch the real `warehouse/` or `landing/`.

## Do not
- Skip, delete or loosen a test to get green.
- Paste a summary from an earlier commit: the header shows the commit it ran on.
