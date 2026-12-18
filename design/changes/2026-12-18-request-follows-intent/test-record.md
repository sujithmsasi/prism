# Test record: a request follows the reviewer's corrections and today's catalog

- Spec: `./spec.md`
- Commit: 64b9510 on `feature/prism-request-intent-catalog` (tree clean)
- Where: Linux, Python 3.13.18, Node 22.23.5; local engine (`local_iceberg`); Chromium through Playwright
- Recorded: 2026-12-18

Status per line: PASS (seen, with evidence), FAIL (seen failing) or NOT OBSERVED (not run, with the reason).

## make verify
```
PRISM verify summary: commit 64b9510, Linux 6.18.44-fc-v2836, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       1260 passed, 41 skipped, 1 warning [104s]
NOT OBSERVED  skipped python tests               41 skipped: 27 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [10s]
PASS          web tests                          348 passed [14s]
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
| A1 | PASS | `test_spec_uses_the_stewards_title_and_model_name` |
| A2 | PASS | `test_old_request_takes_the_accepted_intent_edit_on_redraft`; the heuristic also read the real case (old name gone, one new name) as `payment_gateway_base` |
| A3 | PASS | `test_spec_looks_at_the_catalog_again` |
| A4 | PASS | `test_ai_spec_gets_prisms_facts_and_does_not_repeat_open_questions` |
| A5 | PASS | `test_spec_looks_at_the_catalog_again` (answer, undo, keep) |
| A6 | PASS | `test_rebuild_takes_todays_inputs_and_the_corrected_name` |
| A7 | PASS | `tests/test_object_card.py` (3 tests) |
| A8 | PASS | Vitest "makes catalog names in a flag clickable..."; in the running app a flag naming `net_amount` in `adyen_settlement_detail` opened the panel: no such column, closest net_currency, net_debit, net_credit; local load; 5 of 40 sample rows |
| A9 | PASS | Vitest "says when a name is not in the catalog..." |
| A10 | PASS | `test_mark_build_ready_is_off_while_the_build_made_no_model` |
| A11 | PASS | Vitest "in Build, keeps Mark build ready off..." |

## How the app ran
`prism demo` (seeded and loaded adyen_settlement_detail on the local engine), a request created and accepted to Spec
through `change_requests`, one agent-style flag added to the stored request, `prism serve`, signed in as the
data steward, the chips clicked with Playwright at 1440x900. Spark loads were not run here (PySpark not installed):
the Spark side of "Where the rows are" is covered by `test_card_shows_loads_by_engine_and_a_masked_sample` only.
