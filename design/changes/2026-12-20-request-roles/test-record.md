# Test record: who may do each request step comes from directory groups

- Spec: `./spec.md`
- Run: 2026-12-20, Linux, Python 3.13, Node 22, on feature/prism-request-roles

| # | Result | Evidence |
|---|---|---|
| A1 | PASS | `tests/test_request_roles.py::test_the_mock_directory_lists_people_with_roles_from_their_groups` |
| A2 | PASS | `test_mock_users_sign_in_with_their_employee_id_and_their_groups_show_active` |
| A3 | PASS | `test_only_owners_of_a_need_raise_a_request` |
| A4 | PASS | `test_only_the_area_lead_accepts_the_spec` |
| A5 | PASS | `test_the_engineer_for_a_base_model_is_an_engineer_and_for_a_mart_a_data_scientist` |
| A6 | PASS | `test_the_admin_cannot_approve_and_the_lead_can` |
| A7 | PASS | `test_approval_hands_the_request_back_to_the_engineer_who_makes_it_live` |
| A8 | PASS | `test_the_engineer_hands_make_it_live_to_another_engineer` |
| A9 | PASS | `test_groups_go_proposed_sent_created_and_the_csv_lists_every_group` |
| A10 | PASS | `test_the_access_page_api_and_who_may_change_it` |
| A11 | PASS | `web/src/pages/access.test.tsx` |
| A12 | PASS | `web/src/pages/requests.test.tsx` "after approval, the engineer sees Make it live and others wait", "the lead's button reads Approve" |
| A13 | PASS | `test_in_role_mode_someone_not_signed_in_or_unknown_cannot_act`, and the not-signed-in source change in A10 |
| A14 | PASS | `test_a_draft_changed_after_approval_cannot_go_live_and_the_approval_can_be_taken_back` |
| A15 | PASS | `test_the_approver_cannot_take_make_it_live` |

Also: `test_with_the_prism_sign_in_users_the_old_rules_stay`, `test_the_company_directory_cannot_be_picked_until_it_is_connected`.

Not observed: the steps in the running app on the laptop (sign in as e100261, e100251, e100101 and walk a request).

`make verify` (personal patterns checked with a local `.scrub-patterns`):

```
PRISM verify summary: commit dffd4de + uncommitted changes, Linux 6.18.44-fc-v3140, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       1341 passed, 41 skipped, 1 warning [163s]
NOT OBSERVED  skipped python tests               41 skipped: 27 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [13s]
PASS          web tests                          369 passed [20s]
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
