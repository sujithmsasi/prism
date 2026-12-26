# Test record: a model job config names the columns its object inputs are read by

- Branch feature/prism-model-input-settings, base 5fad2f5
- Date: 2026-12-22

## make verify
```
PRISM verify summary: commit 60cd6ef, Linux 6.18.44-fc-v4990, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       1768 passed, 14 skipped [455s]
NOT OBSERVED  skipped python tests               14 skipped: 6 x could not import 'anthropic'; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             10 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [14s]
PASS          web tests                          411 passed [22s]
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
The first run on this branch failed one test only, `tests/test_sqlglot_pin.py`: this container had sqlglot 30.40.0
and the base branch pins ~=30.41.0. After installing the pinned version the whole run above passed.

## Acceptance
| # | Result | Evidence |
|---|---|---|
| A1 | PASS | `tests/test_model_publish.py::test_model_job_config_names_the_landing_and_history_columns_of_its_inputs` (failed first on 8f8bbee with KeyError `landing_columns`) |
| A2 to A4 | PASS | `tests/test_model_compiled.py::test_pr_check_refuses_a_model_job_config_without_the_column_names_its_object_inputs_need` (failed first on a69a212) |
| A5 | PASS | `tests/test_run_groups.py::test_object_run_group_and_model_job_configs_name_the_same_columns` |

## Not observed
- The runtime reading these settings: it is not in this repository.
- A real domain repository pull request with the new check.
