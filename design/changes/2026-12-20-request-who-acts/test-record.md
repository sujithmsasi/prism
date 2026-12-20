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

Also: `test_after_a_spec_change_the_engineer_who_accepts_the_spec_does_not_keep_the_build` (from review).

`make verify` (personal patterns checked with a local `.scrub-patterns`):

```
PRISM verify summary: commit fa18b3b + review fixes, Linux 6.18.44-fc-v3140, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       1310 passed, 41 skipped, 1 warning [127s]
NOT OBSERVED  skipped python tests               41 skipped: 27 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [10s]
PASS          web tests                          363 passed [15s]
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
