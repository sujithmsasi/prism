# Test record: models publish to the domain repository like ingestion objects

- Spec: `./spec.md`
- Commit: 80f8fed on `feature/prism-model-publish` (stacked on `feature/prism-spark-model-inputs`)
- Where: Linux, Python 3.13, Node 22; local engine and Spark (PySpark 4.1.4, Java 21)
- Recorded by: verifier, 2026-12-10

## make verify
```
PRISM verify summary: commit 3c52f37 + uncommitted changes, Linux 6.18.44-fc-v1478, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       985 passed, 11 skipped [236s]
NOT OBSERVED  skipped python tests               11 skipped: 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [12s]
PASS          web tests                          230 passed [14s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed: https://github.com/gitleaks/gitleaks
PASS          scrub: personal patterns
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
------------------------------------------------------------------------
RESULT: PASS (2 not observed)
```
After verify, cfn-lint was installed: the model Glue template lints clean, and the publish, run group and domain
publish suites (123 tests, cfn-lint checks included) pass. The only change after verify widens the Runner select.

## Acceptance lines
| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `test_model_bundle_files_job_config_and_glue_template` |
| A2 | PASS | `test_emr_serverless_writes_no_template` |
| A3 | PASS | `test_athena_steps_become_a_phase_before_spark` |
| A4 | PASS | `test_publishing_a_model_bumps_its_version_and_records_who` |
| A5 | PASS | `test_model_publish_opens_a_pull_request_and_follows_it` |
| A6 | PASS | `test_a_republish_keeps_the_runner_in_the_repository` |
| A7 | PASS | `test_moving_the_default_moves_an_emr_model_job_without_a_template` |
| A8 | PASS | `test_check_script_checks_a_model_job`, `test_check_script_on_an_emr_model_has_no_template_to_check` |
| A9 | PASS | `test_buildspec_deploys_a_glue_model_and_skips_an_emr_one`, `test_buildspec_from_before_models_is_brought_up_to_date` |
| A10 | PASS | `web/src/components/modelPublish.test.tsx` |
| A11 | PASS | running app on Linux, model merchant_activity: panel and dialog on Glue and EMR Serverless (no GitHub token, so files not compared); screenshots in the project files, model-publish/ |

## Not observed, and who checks it
- A real GitHub repository and CodePipeline deploy of a model job -> data engineer, on the test domain repository
- LUMEN running `prism-model/v1` -> LUMEN team (no release has the model runner yet)
