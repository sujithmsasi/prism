# Test record: AI confidence and a check list before accepting

- Spec: `./spec.md`
- Commit: 4b9699b on `feature/prism-ai-confidence`
- Where: Linux, Python 3.13, Node 22; local engine
- Recorded by: verifier, 2026-12-17

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
```
PRISM verify summary: commit 4b9699b, Linux 6.18.44-fc-v2771, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       1192 passed, 25 skipped [106s]
NOT OBSERVED  skipped python tests               25 skipped: 16 x Spark engine not available: PySpark is not installed; 4 x could not import 'boto3'; 4 x cfn-lint is not installed; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [9s]
PASS          web tests                          326 passed [12s]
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
| A1 | PASS | `tests/test_ai_review.py::test_a_draft_that_keeps_the_sample_key_and_passes_every_check_is_high` (30-row sample) |
| A2 | PASS | `test_a_key_picked_from_names_few_rows_or_retries_are_medium` |
| A3 | PASS | `test_the_model_saying_low_makes_the_draft_need_review`, `test_the_model_can_lower_its_rating_but_never_raise_it` |
| A4 | PASS | `test_an_ai_draft_is_approved_only_with_every_item_ticked` (API: 409 naming open items, then approved with `review_checked`) |
| A5 | PASS | `test_a_rule_based_draft_needs_no_ticks`, `test_a_rule_based_draft_has_no_confidence`; existing lifecycle and onboarding tests unchanged |
| A6 | PASS | `test_the_check_list_names_key_load_pattern_personal_columns_and_rules`, `test_without_personal_names_the_list_still_asks_to_look` |
| A7 | PASS | `test_a_proposal_from_the_spec_alone_is_medium_and_after_reading_data_high`, `test_a_breaking_proposal_or_an_unsure_model_is_low` |
| A8 | PASS | `test_saving_a_proposal_needs_every_item_ticked`; `tests/test_assistant.py` API route with `checked` |
| A9 | PASS | `test_fix_options_say_how_sure_they_are_and_need_their_ticks`, `test_dropping_example_columns_is_low`; `tests/test_request_fixes.py` with ticks |
| A10 | PASS | `test_every_reason_and_check_list_line_is_plain_english` |
| A11 | PASS | `web/src/editor/ai.test.tsx` (panel level, reasons, ticks reset on changed text, full editor: Approve off until ticked, ticks sent), `assistant.test.tsx` (Save off until ticked, ticks sent), `requests.test.tsx` (Fix popup level, Add to queue off until ticked, ticks sent) |
| A12 | PASS | App served on a scratch workspace with a stand-in AI (no real provider call); screenshots looked at: AI draft panel before and after ticking (Approve off, then on), assistant proposal card, Fix with agent popup. |

## Also seen
- No real provider call was made: the model's own rating and the draft come from a stand-in, so how often a real
  model rates itself low was not seen.
- The demo sample has 20 profiled rows, so its draft is not marked down for few rows; it showed medium because the
  stand-in model rated itself medium.
