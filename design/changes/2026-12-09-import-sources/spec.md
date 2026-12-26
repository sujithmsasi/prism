# Spec: Import from AWS Glue or a linked repository; importer fixes (D118)

## Design
- `prism/core/import_sources.py`: `list_glue_jobs`, `fetch_glue_job` (GetJobs, GetJob, S3 GetObject), `job_arguments`
  (Glue's own arguments dropped, secret-like names masked), `repo_files`, `fetch_repo_file` (linked repos only,
  base branch, `.py`/`.sql`, path must be in the tree). `SourceError` carries a message safe to show.
- `prism/core/legacy_import.py`: `analyse` and `create_draft` take `source` and `arguments`; arguments become
  stack parameters or questions; the origin starts the draft's rationale. Importer fixes listed in D118.
- API: `GET .../models/import/glue-jobs`, `POST .../models/import/glue-job`, `GET .../models/import/repo-files`,
  `POST .../models/import/repo-file`; analyse and draft accept `source` and `arguments`.
- UI: source tabs on the Import page (`ImportSources.tsx`): paste or upload, From AWS Glue, From domain repository;
  a source badge and the job's arguments above the analysis.
- `pyproject.toml`: optional extra `aws = ["boto3>=1.35,<2"]`.

## Acceptance
- A1 (test) f-string table names resolve, DataFrame views and reads of the target are not steps, header comments and audit DDL raise no questions. Tests: `test_fstring_constants_resolve_to_tables`, `test_dataframe_views_and_target_reads_are_not_steps`, `test_header_comments_and_audit_ddl_raise_no_questions`.
- A2 (test) Glue jobs are listed across pages (Spark and Python shell only); a job's script and own arguments are read, secrets masked; AWS errors show a code, never ids; without boto3 the message says what to install. Tests: `test_lists_spark_and_python_jobs_across_pages`, `test_fetches_script_and_the_jobs_own_arguments`, `test_aws_errors_are_short_and_never_echo_ids`, `test_without_boto3_the_message_says_how_to_add_it`.
- A3 (test) Job arguments and the origin reach the draft; a masked value never does. Test: `test_glue_job_arguments_and_origin_reach_the_draft`.
- A4 (test) Scripts in a linked repository are listed and read; unlinked repositories, other suffixes, `..` and paths not in the tree are refused; GitHub errors become safe messages. Tests: `test_lists_and_reads_scripts_in_a_linked_repo`, `test_repo_must_be_linked_and_paths_are_checked`, `test_github_errors_become_source_errors`.
- A5 (test) The API lists and reads both sources and passes source and arguments through analysis and draft. Test: `tests/test_import_sources.py::test_api`.
- A6 (Vitest) The Glue tab finds jobs with the chosen profile, loads one and sends its source and arguments to the analysis; the repository tab loads a file. Tests in `web/src/pages/importJob.test.tsx`.
- A7 (app) In the running app, the Import page shows the three source tabs; the repository tab lists the domain's linked repositories.
