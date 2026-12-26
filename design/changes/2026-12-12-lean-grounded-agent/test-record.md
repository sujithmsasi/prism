# Test record: leaner, grounded agent with an AI use log

- Spec: `./spec.md`
- Commit: 92db9b8 on `feature/prism-ai-action-log`
- Where: Linux, Python 3.13, Node 22; local engine
- Recorded by: verifier, 2026-12-12

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
```
PRISM verify summary: commit 92db9b8, Linux 6.18.44-fc-v1607, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       1120 passed, 25 skipped [83s]
NOT OBSERVED  skipped python tests               25 skipped: 16 x Spark engine not available: PySpark is not installed; 4 x could not import 'boto3'; 4 x cfn-lint is not installed; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [10s]
PASS          web tests                          302 passed [13s]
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
| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `tests/test_ai_use.py`: `test_the_fixed_prompt_carries_one_cache_mark_and_the_rules_once`, `test_a_changing_block_stays_after_the_cache_mark`, `test_caching_can_be_switched_off`, `test_a_tool_loop_reads_the_conversation_so_far_from_the_cache`, `test_the_cache_mark_skips_thinking_blocks`, `test_converse_sends_the_cache_marks`; `tests/test_plain_language.py` (rules block last, with the mark) |
| A2 | PASS | `test_every_call_is_logged_with_tokens_cache_cost_and_scope`, `test_a_failed_call_is_logged_without_cost`, `test_prices_cover_bedrock_ids_and_config_wins`, `test_logged_reasons_carry_no_data_values`, `test_the_log_file_moves_aside_when_it_grows` |
| A3 | PASS | `test_a_person_accepting_or_sending_back_settles_earlier_calls`, `test_request_calls_are_tagged_and_totalled_on_the_request`, `test_api_lists_ai_use` |
| A4 | PASS | `test_an_example_that_leaves_out_a_column_the_model_reads_is_caught`, `test_a_name_is_traced_to_its_own_input_through_ctes`, `test_using_join_keys_count_on_both_sides` |
| A5 | PASS | `test_worked_examples_go_back_to_the_agent_until_their_names_match` (left-out `pan_id` join column sent back, corrected example kept), `test_examples_still_wrong_after_two_corrections_are_dropped_and_said`, `test_a_later_failure_keeps_the_earlier_dropped_examples` |
| A6 | PASS | `tests/test_requests.py::test_the_agent_suggests_a_check_and_a_broken_query_falls_back_to_the_rules` (asked again once, then the rules' query with the notice) |
| A7 | PASS | `test_sample_rows_leave_out_audit_columns_cut_long_values_and_fit_the_budget`, `test_catalog_lines_put_focus_objects_first_with_every_column`; `test_worked_examples_go_back...` checks the examples prompt lists only the columns the model reads |
| A8 | PASS | `web/src/pages/aiUse.test.tsx` (4 tests), `requests.test.tsx` AI use line; inside the 302 web tests above |
| A9 | PASS | App served locally with synthetic AI log lines for one request; screenshots looked at: AI use page (totals, parts of PRISM, latest calls), a request page with its AI use line, the AI use page filtered to that request. The demo request was deleted afterwards. |

## Also seen
- A real provider call was not made: every AI call in the tests is a stand-in, so real token counts and cache hits
  were not seen.
- Review findings fixed before this record: names traced to their own input through CTEs (audit columns on many
  inputs no longer ask every input for them), USING join keys counted, engine error kept next to the grounding
  message, quoted values and long numbers taken out of logged reasons, earlier dropped examples kept when a later
  try fails, dated Bedrock model ids priced, no cache mark on thinking blocks, log file moves aside past 4 MB.

## Not observed, and who checks it
- Cache hits on a live Anthropic API key and on Bedrock (cache marks accepted, `cache_read` above 0 on the second
  call) -> developer with a provider key, first run after merge; the AI use page shows the cache share.
- Spark, boto3, cfn-lint and grpc tests (skipped here) -> Windows laptop run.
- gitleaks and personal-pattern scrub -> before copying the repo out.
