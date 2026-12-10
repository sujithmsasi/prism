# Test record: model list actions, mart layer, side-bar tooltips, agent-first new model

- Spec: `./spec.md`
- Commit: 1207bf9 on `feature/prism-model-quick-wins` (clean tree)
- Where: Linux, Python 3.13, Node 22, Chromium (Playwright) at 1600x1000
- Recorded by: verifier, 2026-12-10

## make verify
```
PASS          python tests                       960 passed, 24 skipped [70s]
NOT OBSERVED  skipped python tests               24 skipped: 13 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [10s]
PASS          web tests                          237 passed [12s]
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

## Acceptance lines
| # | Status | Evidence |
|---|---|---|
| A1 | PASS | py: test_mart_is_a_model_layer_and_runs_into_its_own_namespace |
| A2 | PASS | py: test_delete_a_ui_model_removes_draft_published_and_runs |
| A3 | PASS | py: test_delete_a_repo_model_hides_it_in_this_workspace_only |
| A4 | PASS | py: test_delete_refuses_a_model_another_model_reads, test_delete_refuses_a_model_a_workflow_runs |
| A5 | PASS | py: test_model_delete_api |
| A6 | PASS | web: "has a tooltip on every item and Base, Master, Mart and Import under Models" |
| A7 | PASS | web: "shows a tooltip on keyboard focus at once and on hover after a delay" |
| A8 | PASS | web: "filters by layer, status and search" |
| A9 | PASS | web: "opens a new model with the words for the agent" |
| A10 | PASS | web: "selects rows, confirms and deletes them, and reports a refused delete", "selects all shown rows with the header box" |
| A11 | PASS | web: "runs a model from its row menu" |
| A12 | PASS | web: "walks the wizard" asserts Ask the agent is selected on Build for a new model |
| A13 | PASS | Running app (seeded finance_accounting, local engine): Query data and Mart tooltips shown on hover; Models with Base 2, Master 1, Mart 0; Master tab filters; selecting settlement_entry and merchant_activity and deleting gave "Deleted 1 of 2; 1 refused" (merchant_activity used by workflow card_activity_daily; settlement_entry hidden in this workspace); row menu opened; Describe what you need opened a new model with the words shown. Console: the expected 401 before sign-in and the expected 409 for the refused delete only. Screenshots in project files `model-quick-wins/`. |

## Not observed
- Spark engine writing `mart.<model>` (PySpark not installed here); the Spark writer creates the namespace on write.
- Skipped Python tests and gitleaks, as listed above.
- Reviewer agent: the diff was reviewed in this session against the skills (thin-front-ends, company-free, decisions-log, tests-and-verify, onboarding-and-models); no separate reviewer run.
