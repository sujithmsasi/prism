# Test record: the agent's review is done once, and simple fixes are made at once

- Spec: `./spec.md`
- Run: 2026-12-20, Linux, Python 3.13, Node 22, on feature/prism-request-one-review

| # | Result | Evidence |
|---|---|---|
| A1 | PASS | `tests/test_request_one_review.py::test_the_agent_reviews_the_build_in_build_and_mark_build_ready_waits_for_the_points` |
| A2 | PASS | `test_using_a_setting_suggestion_changes_the_model_at_once_with_no_rebuild` |
| A3 | PASS | `test_use_all_suggestions_makes_settings_now_and_queues_the_rest_for_one_rebuild` |
| A4 | PASS | `test_review_shows_what_the_engineer_decided_in_build_and_asks_the_ai_nothing_new` |
| A5 | PASS | `test_a_later_look_raises_only_points_about_what_changed` |
| A6 | PASS | `test_the_agent_tries_once_more_when_an_asked_change_did_not_land`, `test_the_agent_tries_only_once_more` |
| A7 | PASS | `test_at_review_a_queued_setting_change_is_made_by_prism_and_review_goes_on` |
| A8 | PASS | `web/src/pages/requests.test.tsx` "in Build, shows the agent's one review with Use all suggestions ..." |
| A9 | PASS | `web/src/pages/requests.test.tsx` "in Review, a point decided in Build says so ..." |
| A10 | PASS | `test_a_change_the_reviewer_asks_on_a_point_kept_in_build_comes_back_open` |
| A11 | PASS | `test_a_failed_retry_keeps_the_first_build_on_disk` |
| A12 | PASS | `test_a_setting_change_prism_could_not_make_stays_open` |
| A13 | PASS | `test_review_cannot_be_approved_while_verify_lines_fail` |
| A14 | PASS | `web/src/pages/requests.test.tsx` "says when PRISM could not make a setting change" |

Also: `test_use_suggestion_is_refused_for_a_builder_at_review_and_for_a_decided_flag`, `test_use_routes_call_core`.

Not observed: the steps in the running app on the laptop's REQ-5 (the person checks them after pulling), and a real
AI review (tests use a stand-in for the model call).

Older tests changed: tests that moved a request from Build to Verify now decide the agent's Build points first
(`tests/request_helpers.py`, `accept_build`). Two tests in `tests/test_requests.py` now expect the point the
reviewer asked to change to be open again in Build after the rebuild. The Review reuse test compares the Build
findings as a subset, because Review adds the rule finding about lines a person confirmed at Verify.

`make verify` (personal patterns checked with a local `.scrub-patterns`):

```
PRISM verify summary: commit 80cfd34 + uncommitted changes, Linux 6.18.44-fc-v3140, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       1325 passed, 41 skipped, 1 warning [141s]
NOT OBSERVED  skipped python tests               41 skipped: 27 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [10s]
PASS          web tests                          366 passed [15s]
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
