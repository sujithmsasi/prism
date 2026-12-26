# Test record: a request's type sets its steps

- Spec: `./spec.md`
- Run: 2026-12-20, Linux, Python 3.13, Node 22, on feature/prism-request-types

| # | Result | Evidence |
|---|---|---|
| A1 | PASS | `tests/test_request_types.py::test_the_type_defaults_from_the_model_and_light_types_need_a_model` |
| A2 | PASS | `test_a_minor_fix_skips_intent_spec_and_plan_and_goes_straight_to_the_engineer` |
| A3 | PASS | `test_a_minor_fix_that_changes_the_logic_moves_up_to_change` |
| A4 | PASS | `test_asking_to_change_the_spec_moves_a_minor_fix_up` |
| A5 | PASS | `test_an_emergency_goes_live_after_verify_and_a_lead_reviews_it_later` |
| A6 | PASS | `test_in_role_mode_only_the_area_lead_reviews_an_emergency_later` |
| A7 | PASS | `test_the_admin_edits_the_types_once_for_everyone` |
| A8 | PASS | `test_the_api_takes_the_type_and_the_late_review` |
| A9 | PASS | `web/src/pages/access.test.tsx` (request types) |
| A10 | PASS | `web/src/pages/requests.test.tsx` "a live emergency fix asks a lead to review it, and skipped steps are marked" |
| A11 | PASS | `test_at_capture_a_light_type_names_the_engineer_next_and_the_emergency_says_its_review_days` |
| A12 | PASS | `test_a_request_made_before_types_keeps_every_step` |
| A13 | PASS | `web/src/pages/requests.test.tsx` "in Verify, an Emergency's button says Make it live and that a lead reviews it later" |
| A14 | PASS | `web/src/pages/requests.test.tsx` "offers only the request types switched on, and says what each is for" |
| A15 | PASS | `web/src/pages/requests.test.tsx` "a Minor fix at Capture goes straight to the engineer" |

Not observed: the steps in the running app on the laptop (raise a Minor fix and an Emergency on a model and walk them).

`make verify` (personal patterns checked with a local `.scrub-patterns`):

```
PRISM verify summary: commit 09554da + uncommitted changes, Linux 6.18.44-fc-v3140, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       1351 passed, 41 skipped, 1 warning [142s]
NOT OBSERVED  skipped python tests               41 skipped: 27 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [11s]
PASS          web tests                          374 passed [16s]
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
