# Test record: all eleven acceptance lines pass

- Spec: `./spec.md`
- Commit: 3a82f72 on `feature/prism-speed-register` for the acceptance lines, and `e994dfb` for the checks below.
  Between them the decision number changed from D182 to D183, and the base branch was merged in, last with pull
  requests 136 and 138. The Spark tests ran too, with the Iceberg jar from `PRISM_SPARK_JARS`
- Where: Linux, Python 3.13.18, Node v22.24.0; local engine, Chromium through Playwright; synthetic data, with
  throwaway landing and warehouse folders
- Recorded by: verifier agent, 2026-12-22

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Run as `python scripts/verify.py`, because the packages are in a virtual environment.
```
PRISM verify summary: commit e994dfb, Linux 6.18.44-fc-v4990, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       1924 passed, 15 skipped, 1 warning [666s]
NOT OBSERVED  skipped python tests               15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             10 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [20s]
PASS          web tests                          435 passed [27s]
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
Screenshots are kept outside the repo, in a temporary folder. The walk was done as the demo
user `engineer`. The `test` lines were also run by name: 42 passed in `tests/test_freshness.py` and
`tests/test_register.py`, and 10 passed in `web/src/pages/register.test.tsx`.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `test_seeded_specs_are_written_back_unchanged` PASSED. It compares the written YAML with the file, for every seeded object. |
| A2 | PASS | `test_a_refresh_must_fit_its_speed` PASSED for `[intraday-1 day]` and `[end_of_day-30 minutes]` (4 cases in all). It checks objects and models, and that the error is on `refresh`. |
| A3 | PASS | Table register shows "33 of 33 tables": 14 objects, 13 base copies, 3 child tables and 3 models, the same as the seeded specs. Each row shows its speed and refresh. The 3 models have no speed in the seeds, so they show "Not set". `1-register.png` |
| A4 | PASS | The filter Speed to check shows 2 of 33 tables: `bank_transfer` and `payment_in_transit`. Reason shown: "The speed is Intraday, but no published master or mart uses this table. Change it to End of day, or publish the model that needs it." `2-speed-to-check.png` |
| A5 | PASS | In the editor: Speed from Intraday to End of day, Save draft, Approve, Publish version 2, then "Version 2 is live". The register then shows End of day, 1 day, with no speed flag. Speed to check lists only `bank_transfer`. `3-editor-speed.png`, `4-published.png`, `5-register-after-a5.png` |
| A6 | PASS | In the designer: Speed to Intraday, Save draft, Publish ("Published with 10 target columns"). The register then says: "This table is refreshed every 30 minutes, but it reads slower tables: onetimetransaction (every 1 day), paninfo (every 1 day)." `6-designer-target.png`, `8-register-after-a6.png` |
| A7 | PASS | Before: 33 rows "Not named". Edit domain, Owner set to "Finance data team", Save details. After: all 33 rows show that owner, marked "Domain owner", and the "no named owner" note is gone. `9-register-after-a7.png` |
| A8 | PASS | `GET /api/domains/finance_accounting/register/export` with `format=csv` and `format=json`: both 200, with 33 lines each for the 33 tables, in the same order. Refresh is also given as `P1D` or `PT30M`; it is blank for the 3 models with no speed. Export CSV and Export JSON on the page download too. |
| A9 | PASS | `python -m prism register finance_accounting --format csv` (with the throwaway `--config`): exit 0, and the output is byte for byte the same as the API export, before and after the changes in A5 to A7. |
| A10 | PASS | `test_one_used_child_table_justifies_the_speed_of_its_object` PASSED: flagged before the child table is used, not flagged after. |
| A11 | PASS | Vitest "keeps the owner and speed when the agent or a suggestion redraws a model (A11)" passed; it covers only the helper that keeps the values. In `web/src/pages/models.test.tsx`, "keeps the speed a person set through a suggestion" passed too; it covers the designer. The designer was also walked: Intraday, 20 minutes, delay 10 minutes and the owner were all kept after Start a visual mapping, and again after an agent draft was applied. The agent used its rule-based drafter. `10-designer-after-agent.png` |

## Also seen
- Browser console: only the expected 401 from `/api/auth/me` before sign-in. No errors or warnings after sign-in.
- App log: no errors.
- An own refresh of 45 minutes on `bank_transfer` was still there after the draft was saved and the page reloaded.
- The object page shows the speed with its refresh: "End of day, every 1 day". `11-object-page.png`
- The tests for A11 cover the suggestion in the designer. For the agent path, applying a draft in the designer was
  seen only in this walk.

## Not observed, and who checks it
- 45 skipped Python tests: 30 need PySpark, 6 `anthropic`, 5 `cfn-lint`, 3 `boto3`, 1 `grpc` -> engineer, on a
  machine with the extras installed, before merge
- Scrub for secrets (gitleaks is not installed) and for personal patterns (no `.scrub-patterns` file) -> engineer,
  `make scrub` before anything is copied out of this repo
- A11 with a draft from a real AI model (no AI connection here) -> engineer, on a machine with an AI connection
- LUMEN reading a spec that sets the new fields (a risk in the spec, not an acceptance line) -> engineer, before such
  a spec is run in AWS
