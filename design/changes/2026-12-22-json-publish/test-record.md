# Test record: publish a JSON object to the domain repository (D180)

- Spec: `./spec.md`
- Where: Linux, Python 3.13, Node 22; a stand-in for GitHub, no AWS account
- Data: synthetic only

| Line | Evidence | Result |
| --- | --- | --- |
| A1 | In the running app, link on LUMEN 0.3.1: files shown, "Open pull request" is off, one message says why, two are things to check | PASS |
| A2 | In the running app, link on LUMEN 0.8.0: "Open pull request" is on, the same two things to check | PASS |
| A3 | `test_an_older_release_shows_the_files_but_cannot_be_published` | PASS |
| A4 | `test_job_config_says_how_the_file_is_split_and_loaded`, `test_the_working_files_are_outside_the_landing_folder` | PASS |
| A5 | `test_the_other_split_jobs_keep_their_shape`, `test_only_json_objects_use_it` | PASS |
| A6 | `test_the_template_passes_cfn_lint` with cfn-lint 1.64, `test_pull_request_checks_accept_the_files` | PASS |
| A7 | `test_a_wrong_limit_keeps_the_default`, `test_too_large_limits_are_cut`, `test_the_lambda_always_has_time_to_save_its_place` | PASS |
| A8 | `test_a_run_group_with_a_json_member_cannot_be_published` | PASS |
| A9 | `test_lowering_the_domains_release_never_moves_a_json_job_below_what_it_needs` | PASS |

## Also seen
- A code review before the pull request found two ways past the hold: a run group with a JSON object, and a change of the
  domain's LUMEN release to an older one. The failing tests were committed first, then the fixes.

## Not observed, and who checks it
- A deploy or a run in AWS -> LUMEN, when a release has `json_split`
- Whether one Lambda reads as fast as the test machine -> LUMEN, on the first real file
