# Test record: all 11 acceptance lines pass; one of the two extra fixes has a gap

- Spec: `./spec.md`
- Commit: 9d1d086 on `feature/prism-rest-api-source` (tree clean before the checks)
- Where: Linux (Ubuntu 24.04), Python 3.13.18, Node v22.23.5; local engine, and Spark (PySpark 4.1.4) for A10
- Recorded by: verifier agent, 2026-12-22

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Run as `python scripts/verify.py`.
```
PRISM verify summary: commit 9d1d086, Linux 6.18.44-fc-v4990, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       1571 passed, 42 skipped, 1 warning [162s]
NOT OBSERVED  skipped python tests               42 skipped: 28 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             10 golden cases, score 1.00 [2s]
PASS          web build (type check + bundle)     [12s]
PASS          web tests                          395 passed [18s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed: https://github.com/gitleaks/gitleaks
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file (or only blank lines): add your personal details, one per line
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
------------------------------------------------------------------------
RESULT: PASS (3 not observed)
```

## Acceptance lines
The app ran on a clean throwaway root with synthetic data, walked in Chromium at 1440x900. Screenshots are kept
outside the repo. The main path (A1 to A6) was walked twice, with the same results.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | Add source data shows "REST API", "Runs", as its own tile, next in the list after "Salesforce", "Spec only". At this width it starts a new row. Screenshot `1-tile.png` |
| A2 | PASS | New system `bookings`, "Use the demo API": the card shows "Set", "Demo API", the address `mock://demo-api`, the sign-in type and 60 calls a minute. No key is shown. Screenshot `2-connection.png` |
| A3 | PASS | Sign-in, Paging, Key and Date filter say "Checked"; Deleted records says "Not known yet". The command on the screen then has `X-Api-Key: [secret]`. Screenshot `3-checks.png` |
| A4 | PASS | Deletes set to `$.status` = `deleted`, rule-based draft, Approve, Publish version 1, Run now: "loaded and reconciled", 240 rows in landing, staging and datalake, "+240 new", tests 7/7. Screenshot `4-run.png` |
| A5 | PASS | The run shows "+2 new, 4 changed, 1 unchanged, 1 removed". In the datalake table, BT-000008, BT-000021 and BT-000034 each have a closed and a current version. BT-000060 (deleted) has no current version. 246 versions, 241 current. "Schema change flagged" names `$.channel`, and the load went on |
| A6 | PASS | Range 2026-10-05 to 2026-10-08: "loaded and reconciled", 225 rows, all unchanged. The saved place was 05:32:27 UTC before and after. The next "Pull changes" asked from 05:22:27, which is that place less the 10 minute overlap. Screenshot of the date fields `5-date-range.png` |
| A7 | PASS | `test_a_curl_command_fills_in_the_form_and_its_key_is_hidden`, `test_each_sign_in_is_recognised_and_never_shown`, `test_a_key_is_hidden_however_it_is_written`: passed. Also searched the throwaway specs, warehouse, landing and logs for the keys used in the walk: none found |
| A8 | PASS | `test_try_it_finds_a_filter_the_api_ignores_and_a_wrong_key`, `test_try_it_says_when_paging_does_not_move`, `test_an_api_that_does_not_move_on_is_stopped`, `test_a_short_pull_is_tried_once_more_then_loads_nothing`, `test_a_record_pushed_out_by_a_repeated_one_is_a_short_pull`: passed |
| A9 | PASS | `test_a_changed_connection_or_time_zone_needs_a_new_check`, `test_the_draft_asks_a_person_to_tick_only_what_try_it_did_not_prove`: passed |
| A10 | PASS | `pytest -q -rs tests/test_rest_api_pull.py -m spark`: "1 passed, 20 deselected in 20.61s", not skipped |
| A11 | PASS | `POST /api/objects/finance_accounting/bookings_booking_times/domain-repo/publish`, with a made-up repository link: 409 "REST API pull (Lambda, then the split load) cannot be published yet. It needs LUMEN 0.7.0 or later. Until then, use Run now in PRISM." |

For A7 to A9, the three `tests/test_rest_api_*.py` files gave "138 passed, 1 deselected" (the one left out is A10).

## Fixes walked as well
| Fix | Status | Evidence |
|---|---|---|
| Reading the cleaned curl text again keeps the connection working | PASS | Try it still passed after the second read in all three cases: the demo connection, a connection saved from the demo command, and a small local HTTP API that checks its key. With the demo connection the second read also shows an error; see "Also seen" |
| Checks say they are out of date after the address or the sign-in type changes | PASS | "A setting or the connection changed after this check. Try it again to be sure." is shown |
| Checks say they are out of date after only the key changes | FAIL | On the local HTTP API, a wrong key was saved with "Change". All checks stayed "Checked", with no message. Try it then said "Did not work", status 401. A comment in `rest_source.py` (`_fingerprint`) says a new key is left out on purpose, so a person must decide if this is right |

## Also seen
- After "Use the demo API" and "Use a demo command", reading the cleaned command again gives a 400: "the key in this
  command is hidden. Paste the command again with its real key". The demo connection signs in with OAuth and the
  command has an API key, so PRISM takes them as different sign-ins. The advice does not help, as PRISM did not use
  that key the first time. The saved connection is not changed.
- When the API cannot be reached, Try it took about 18 seconds. The old "Checked" list stays on the screen meanwhile.
- The console showed only failed-call messages: 401 before sign-in, 404 twice when a new draft opens in the editor
  (the object is not published yet) and the 400 above. There were no page errors.

## After the walk
- be4788e lets the demo command be read twice: the sign-in stays, with a note. Seen in a test
  (`test_the_demo_command_can_be_read_twice`), not walked again.
- A new key for the same sign-in keeps the checks on purpose (D177): a wrong key stops the next call with a clear message.
- `python scripts/verify.py` was run again on be4788e, with only this file not committed:

```
PRISM verify summary: commit be4788e, Linux 6.18.44-fc-v4990, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       1572 passed, 42 skipped, 1 warning [163s]
NOT OBSERVED  skipped python tests               42 skipped: 28 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             10 golden cases, score 1.00 [2s]
PASS          web build (type check + bundle)     [12s]
PASS          web tests                          395 passed [17s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed: https://github.com/gitleaks/gitleaks
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file (or only blank lines): add your personal details, one per line
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
------------------------------------------------------------------------
RESULT: PASS (3 not observed)
```

## Not observed, and who checks it
- `make eval-live` -> a person with an AI key, before merge. No AI key here. The stand-in AI evals passed.
- "Draft with AI" on the REST API screen -> the same person. Only the rule-based draft was walked.
- 42 Python tests skipped by verify (28 need Spark; the others need packages that are not installed here) -> a machine
  with those installed. Of the Spark tests, only A10 was run separately.
- Scrub for secrets (gitleaks) and for personal patterns (`.scrub-patterns`) -> the repo owner, before copying
  anything out.
