# Spec: Import an existing job (D116)

## Design
Design in `docs/master-workflows.md` ("Import an existing job, with the agent", D94); what is built is D116.
- `prism/core/legacy_import.py`: reads Python with `ast` (string constants and f-strings passed to `spark.sql`,
  the temporary views they become, string variables) or plain SQL split on `;`; parses with sqlglot (Spark) and
  writes steps in DuckDB SQL. Recognises `latest_per_key` and `aggregate`; physical tables matched to objects and
  models by name, the rest listed; joins to the job's own target and hash, audit and flag columns removed;
  MERGE / CREATE TABLE AS / INSERT become the load; findings with line numbers. `create_draft` saves the draft.
- API: `POST /api/domains/{d}/models/import/analyse` and `/import/draft`.
- UI: "Import existing job" on the Models page; the import page (paste or upload, analyse, map tables, review
  steps, replacements and questions, key, create draft opening the designer).

## Acceptance
- A1 (test) A PySpark job becomes typed and SQL steps with aliases for physical tables, an output and a merge load. Test: `test_python_job_becomes_typed_and_sql_steps`.
- A2 (test) Boilerplate becomes declarations, and a job that marks consumed rows reads changes. Test: `test_boilerplate_becomes_declarations`.
- A3 (test) Environment values, local time, duplicate removal, commented-out conditions, casted and trimmed keys are questions with lines, kept on the draft. Test: `test_questions_are_listed_never_decided`.
- A4 (test) The draft previews on synthetic data. Test: `test_draft_builds_and_previews`.
- A5 (test) Unknown tables must be mapped; the mapping names the input. Test: `test_unknown_tables_must_be_mapped`.
- A6 (test) Create draft saves it once; plain SQL scripts import; empty scripts are refused. Tests: `test_create_draft_saves_the_model`, `test_plain_sql_script`, `test_nothing_to_import`, `test_api`.
- A7 (Vitest) The import page analyses, asks for unmapped tables, sends mapping and key, opens the designer. Tests in `web/src/pages/importJob.test.tsx`.
- A8 (app) In the running app, Import existing job with the fixture script creates `merchant_master`, which opens on its steps and previews.
