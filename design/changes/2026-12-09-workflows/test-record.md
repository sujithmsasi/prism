# Test record: Workflows (D117)

- Date: 2026-12-09, branch `feature/prism-workflows`
- A1 to A6: pytest, `tests/test_workflows.py` (see the `make verify` summary in the pull request).
- A7: Vitest, `web/src/pages/workflows.test.tsx`.
- A8 (app): seen. `python -m prism serve`, signed in as the demo engineer, APS connected to the sample database,
  `card_activity_daily` run for 2026-11-30 with "Don't wait for inputs": status Succeeded, 7 succeeded, 0 failed,
  1 skipped (`tell_oncall`, condition was false); `merchant_master` audited 4 checks, then merged 3 rows.
  Before the sample database was connected, the same run failed on both loads and skipped every dependent, as
  the failure policy says.
- Spark engine for workflow model nodes: not observed (no PySpark in this environment).
