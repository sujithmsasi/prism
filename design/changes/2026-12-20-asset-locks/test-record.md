# Test record: only the person who holds an asset's lock changes it

- Spec: `./spec.md`
- Run: 2026-12-20, Linux, Python 3.13, Node 22, on feature/prism-request-locks

| # | Result | Evidence |
|---|---|---|
| A1 | PASS | `tests/test_asset_locks.py::test_with_the_prism_sign_in_users_nothing_is_locked` |
| A2 | PASS | `test_a_published_model_is_read_only_and_a_new_one_is_locked_to_its_maker` |
| A3 | PASS | `test_a_published_model_is_read_only_and_a_new_one_is_locked_to_its_maker` |
| A4 | PASS | `test_someone_not_signed_in_changes_nothing` |
| A5 | PASS | `test_a_request_locks_its_model_to_the_engineer_until_it_is_dropped` |
| A6 | PASS | `test_a_second_request_waits_for_the_first_ones_lock` |
| A7 | PASS | `test_the_lead_opens_a_published_ingestion_object_for_an_engineer` |
| A8 | PASS | `test_hand_over_and_the_admin_release` |
| A9 | PASS | `test_workflows_follow_the_lock_too` |
| A10 | PASS | `test_the_api_shows_the_lock_and_refuses_with_409` |
| A11 | PASS | `web/src/components/assetLock.test.tsx` (locks off, read-only model, request lock, lead opens, admin releases) |
| A12 | PASS | `test_going_live_lets_the_requests_lock_go` |
| A13 | PASS | `test_outside_the_request_its_engineer_only_edits_the_draft` |
| A14 | PASS | `test_a_roll_back_does_not_give_its_raiser_the_model` |
| A15 | PASS | `test_a_data_scientist_makes_a_mart_model_and_an_engineer_does_not` |
| A16 | PASS | `test_a_refused_save_locks_nothing` |
| A17 | PASS | `test_only_the_named_person_asks_the_agent_for_a_missing_file` |
| A18 | PASS | `test_a_failed_step_does_not_keep_a_lock` |
| A19 | PASS | `test_a_new_run_group_is_locked_to_its_maker_and_a_lead_may_publish_it` |
| A20 | PASS | `test_a_renamed_asset_keeps_its_lock_and_history` |
| A21 | PASS | `web/src/components/assetLock.test.tsx` (not published, hand over) |

Not observed: the steps in the running app on the laptop (sign in as e100101, e100102 and e100251 and try the lock
card on a model, an ingestion object and a workflow). Lock checks on source system rename and delete, Reset local
data, LUMEN pins and start mode are out of scope (D171).

`make verify` (personal patterns checked with a local `.scrub-patterns`):

```
PRISM verify summary: commit e562814 + uncommitted changes, Linux 6.18.44-fc-v3140, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       1369 passed, 41 skipped, 1 warning [164s]
NOT OBSERVED  skipped python tests               41 skipped: 27 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [12s]
PASS          web tests                          381 passed [19s]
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
