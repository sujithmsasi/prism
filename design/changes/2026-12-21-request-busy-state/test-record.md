# Test record: request busy state (D172)

| Line | How | Result |
| --- | --- | --- |
| A1 | `test_the_request_shows_what_prism_is_doing_and_refuses_a_second_action`, `test_other_requests_are_not_marked_busy` | PASS |
| A2 | same test, and `test_the_api_shows_the_work_and_says_why_a_second_click_is_refused` (HTTP 409) | PASS |
| A3 | same test (own answer and later reads), `test_a_failed_action_frees_the_request` | PASS |
| A4 | page test "opened again while PRISM works on the request ..." | PASS |
| A5 | page test "when an action is refused, reads the request again ..." | PASS |
| A6 | `test_sending_queued_changes_twice_says_they_were_already_sent` | PASS |

The failing tests were committed before the fix and failed on it (5 Python, 2 page tests).
`make verify` on 0928ae8: RESULT: PASS (3 not observed: Spark/boto3/anthropic skips, gitleaks not installed, no
.scrub-patterns in this checkout). Not observed in the running app on the Windows laptop.
