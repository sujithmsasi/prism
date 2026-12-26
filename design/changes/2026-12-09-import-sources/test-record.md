# Test record: Import from AWS Glue or a linked repository (D118)

- Date: 2026-12-09, branch `feature/prism-import-sources`
- A1 to A5: pytest, `tests/test_legacy_import.py` and `tests/test_import_sources.py` (AWS and GitHub are faked;
  see the `make verify` summary in the pull request).
- A6: Vitest, `web/src/pages/importJob.test.tsx`.
- A7 (app): seen. `python -m prism serve`, signed in as the demo engineer, Models > Import existing job shows the
  tabs Paste or upload, From AWS Glue (profile, region, job name filter, Find jobs) and From domain repository
  (no repository linked on the seeded domain, so the tab says to link one with Edit domain). Without boto3,
  `GET .../models/import/glue-jobs` answers 422 with "Reading Glue jobs needs boto3: pip install -e ".[aws]"".
- A real Glue account and a real linked GitHub repository: not observed (no AWS credentials or linked repository
  in this environment).
