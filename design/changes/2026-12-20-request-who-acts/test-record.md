# Test record: the right person builds a request and a different person reviews it

- Spec: `./spec.md`
- Run: 2026-12-20, Linux, Python 3.13, Node 22, on feature/prism-request-who-acts

| # | Result | Evidence |
|---|---|---|
| A1 | PASS | `tests/test_request_assignees.py::test_a_steward_who_corrected_the_intent_can_still_review` |
| A2 | PASS | `test_whoever_accepted_the_build_cannot_review_it` |
| A3 | PASS | `test_the_person_who_accepted_the_spec_cannot_build_it` |
| A4 | PASS | `test_an_old_request_with_no_engineer_waits_for_one` |
| A5 | PASS | `test_review_sends_an_old_request_back_to_the_engineer_not_the_reviewer` |
| A6 | PASS | `test_a_change_check_does_not_look_for_the_model_or_step_names` |
| A7 | PASS | `web/src/pages/requests.test.tsx` "an old request with no engineer asks for one before anyone builds" |

Not observed: the steps in the running app on the laptop's REQ-5 (the person checks them after pulling).
One older test changed: `test_a_live_request_rolls_back_through_a_new_request_with_the_old_spec` had the steward
accept Verify and then approve Review, which D167 now refuses; the originator accepts Verify instead.

`make verify`: RESULT: PASS (python 1309 passed, web 363 passed; not observed: gitleaks not installed, 41 skipped
python tests for Spark, anthropic, cfn-lint, boto3, grpc). Personal patterns: PASS with a local `.scrub-patterns`.
