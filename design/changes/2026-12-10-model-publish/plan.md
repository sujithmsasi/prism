# Plan: models publish to the domain repository like ingestion objects

- Spec: `./spec.md`

1. `job_bundle`: `MODEL_CONTRACT`, `ModelBundle`, `model_job_config`, `render_model_cloudformation`, `render_model`;
   deploy files deploy model jobs and skip ones without a template (legacy variants kept for upgrade).
2. `repo_link.model_path`, `lumen_pins` models kind, `modelling.publish_model` bumps the version.
3. `domain_publish`: preview, open pull request, first commit, status; `keep_lumen_consistent` handles models.
4. `prism_check.py`: `check_model`.
5. API routes under `/api/domains/{d}/models/{m}/domain-repo/*` and `/lumen-pin`.
6. UI: `ModelDomainRepoPanel` on the Review and publish step; `PublishDialog` and `LumenPinRow` take a model.
7. Tests (pytest, Vitest), D129, docs, make verify, test record.
