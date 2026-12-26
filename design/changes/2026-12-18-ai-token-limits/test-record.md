# Test record: output limits per call and Bedrock limit use

- Spec: `./spec.md`
- Commit: `feature/prism-ai-token-limits` at 476e5da
- Where: Linux, Python 3.13.18, Node 22.23.5; local engine; no AI provider (stand-in client in tests)
- Recorded by: verifier, 2026-12-18

Status per line: PASS (seen, with evidence), FAIL (seen failing) or NOT OBSERVED (not run, with the reason).

## make verify
```
PRISM verify summary: commit 476e5da, Linux 6.18.44-fc-v2836, Python 3.13.18, Node v22.23.5
PASS          python tests                       1283 passed, 32 skipped [131s]
NOT OBSERVED  skipped python tests               32 skipped: 27 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [12s]
PASS          web tests                          358 passed [16s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file (or only blank lines)
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
RESULT: PASS (3 not observed)
```

## Acceptance lines
| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `test_each_feature_asks_for_its_own_output_limit` |
| A2 | PASS | `test_config_changes_one_features_limit` |
| A3 | PASS | `test_an_answer_cut_at_its_limit_is_not_used_and_says_what_to_change`, `test_a_cut_answer_outside_any_step_names_no_setting` |
| A4 | PASS | `test_bedrock_invoke_counts_output_at_the_burndown_rate` |
| A5 | PASS | `test_bedrock_mantle_and_the_anthropic_api_have_no_burndown` |
| A6 | PASS | `test_burndown_rates_by_model_and_config_wins` |
| A7 | PASS | `test_totals_sum_limit_use_and_the_largest_hold`, `test_invoke_calls_with_an_unknown_rate_are_counted_apart_from_mantle` |
| A8 | PASS | `test_a_failed_bedrock_call_records_no_limit_use` |
| A9 | PASS | `aiUse.test.tsx`: shows Bedrock limit use, each call's limit and answers cut short |
| A10 | PASS | `aiUse.test.tsx`: separate limits on mantle; no Bedrock column for other providers |

## Not observed
- A real Bedrock call: no AWS account in this run. Burndown rates were read from the Bedrock model cards for
  Opus 5.5, Sonnet 5.5, Haiku 5.5 and Fable 5.2 (10x) on 2026-12-18.
- The page in a browser: covered by the web tests only.
