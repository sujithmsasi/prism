# Test record: sensitive-data guard before every AI call

- Spec: `./spec.md`
- Commit: f5e5ed9 on `feature/prism-sensitive-data-guard`
- Where: Linux, Python 3.13, Node 22; local engine
- Recorded by: verifier, 2026-12-17

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
```
PRISM verify summary: commit f5e5ed9, Linux 6.18.44-fc-v2771, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       1200 passed, 25 skipped [124s]
NOT OBSERVED  skipped python tests               25 skipped: 16 x Spark engine not available: PySpark is not installed; 4 x could not import 'boto3'; 4 x cfn-lint is not installed; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [11s]
PASS          web tests                          330 passed [14s]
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
| A1 | PASS | `tests/test_sensitive_data.py`: `test_value_checks_find_emails_cards_ibans_and_phones_only`, `test_a_mask_keeps_the_format_and_nothing_else` |
| A2 | PASS | `test_the_default_scheme_is_the_one_in_the_example_config`, `test_an_organisation_scheme_replaces_the_default`, `test_a_broken_scheme_is_refused_with_the_reason` (4 cases) |
| A3 | PASS | `test_a_label_comes_from_the_spec_then_the_name_then_the_values`, `test_file_headers_are_matched_like_column_names`, `test_one_value_in_many_does_not_flag_a_column`, `test_the_existing_review_check_uses_the_same_names` |
| A4 | PASS | `test_rows_are_masked_or_hidden_and_the_report_names_columns_only`, `test_text_that_quotes_a_value_is_scrubbed`, `test_tool_results_of_any_shape_are_masked` |
| A5 | PASS | `test_no_email_card_or_iban_leaves_in_any_ai_call` (provider stand-in records the sent messages; log line and file checked for values) |
| A6 | PASS | `test_onboarding_proposes_labels_without_ai`; also seen in the running app (below) |
| A7 | PASS | `test_ai_drafting_sees_masked_values_only_and_cannot_lower_a_label`, `test_a_retry_message_never_quotes_a_sensitive_value` |
| A8 | PASS | `test_the_model_agent_masks_its_input_rows`, `test_assistant_query_results_reach_the_model_masked`, `test_labels_on_a_domain_spec_are_used` |
| A9 | PASS | `web/src/editor/sensitive.test.tsx`: SensitivitySelect and Settings > Sensitive data tests |
| A10 | PASS | `web/src/editor/sensitive.test.tsx`: "marks an AI use call that was masked" |
| A11 | PASS | Running app on port 8765: a sample with shopper emails and card numbers onboarded with AI off gave `Shopper Email: confidential`, `Card: restricted`; the editor's Sensitivity column and Settings > Sensitive data seen in screenshots |

## Not observed
- A real provider call (Anthropic API or Bedrock): no key in this environment. The provider was a stand-in that
  records what PRISM sends.
- The AI use page badge was seen with a log line written directly, not from a live AI call.
