# Test record: request example scope (D173)

| Line | How | Result |
| --- | --- | --- |
| A1 | `test_an_example_another_request_wrote_runs_but_does_not_decide_this_requests_line` | PASS |
| A2 | `test_an_unmarked_example_already_on_the_published_model_belongs_to_earlier_work` | PASS |
| A3 | `test_examples_the_agent_writes_are_marked_with_the_request_and_never_replace_earlier_ones` | PASS |
| A4 | `test_lines_needing_examples_ignores_covers_from_other_requests` | PASS |
| A5 | `test_a_failing_example_names_the_columns_that_differ_from_the_closest_row` | PASS |
| A6 | page tests "a failing example shows only the columns that differ" and the Build report test | PASS |

The Python tests were committed before the fix and failed on it (5 of 5; A2's test reproduced the wrong line).
`make verify` on 5e7a10e: RESULT: PASS (3 not observed: Spark/boto3/anthropic skips, gitleaks not installed, no
.scrub-patterns in this checkout). Not observed in the running app on the Windows laptop: after pulling, REQ-6
needs Verify > Run again.
