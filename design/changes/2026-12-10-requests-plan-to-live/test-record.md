# Test record: requests, plan to live

- Spec: `./spec.md`
- Date: 2026-12-10
- Environment: Linux, Python 3.13, Node 22, local engine, no LLM connection (rule-based agent), no domain repository linked

## make verify

```
PRISM verify summary: commit 40e08c1 + uncommitted changes, Linux, Python 3.13.18, Node v22.23.5
PASS          python tests                       1010 passed, 27 skipped [79s]
NOT OBSERVED  skipped python tests               27 skipped: 16 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [10s]
PASS          web tests                          264 passed [13s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed
PASS          scrub: personal patterns
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
RESULT: PASS (2 not observed)
```

## Acceptance walk (running app, Playwright)

REQ-1 had been accepted at Spec before this slice, so it sat at Plan with no plan.md. The page showed "The agent has not written plan.md for this stage yet" with a Draft plan.md button; the walk used it.

| # | Result | Seen |
|---|---|---|
| A1 | PASS | Draft plan.md: plan.md v1 with a Checks row for A1 (test, key_unique), A2 and A3 (person) |
| A2 | PASS | Accept plan.md: stage Build, model draft settled_amount_merchant_day_reconciliation, link to the Models page, build.md "A new model" |
| A3 | PASS | Mark build ready: stage Verify, A1 PASS, A2 and A3 NOT OBSERVED, Send to review disabled with "A person confirms A2, A3 first" |
| A4 | PASS | A2 and A3 confirmed with a note: test-record.md v3 Result PASS, Send to review enabled |
| A5 | PASS | review.md with findings and the evidence table (file, version, accepted by). The card-like flag was not raised here because the output had no card-like column; it is covered by `test_build_verify_review_live` |
| A6 | PASS | signed in as engineer (the originator): Approve and publish refused, "another person approves it" |
| A7 | PASS | signed in as steward: stage Live, "settled_amount_merchant_day_reconciliation v1 published by Data steward" |
| A8 | PASS | Vitest (`blocks accepting the spec until the flags are decided`); the spec flags on REQ-1 had been decided before the walk |
| A9 | PASS | pytest only (`test_failing_check_blocks_and_send_back_rebuilds`) |
| A10 | PASS | pytest only (`test_verify_sql_cannot_read_files`) |

Open domain repo pull request was pressed on the live request and refused plainly because the domain links no repository; opening a real pull request was NOT OBSERVED. A real LLM drafting the plan, the model or the review was NOT OBSERVED.

## Found during the walk and fixed

- A request accepted at Spec before this slice raised a server error on accept (no plan.md). Fixed with the Draft button and an accept block.
- Building on payment_in_transit failed in synthetic rows for Qlik header columns (`header__change_seq`). Fixed in `sample_data`, with a regression test; a draft failure now returns a message instead of a server error.

## Known gap

With no LLM, the rule-based build takes the first input's key, so a "one row per merchant per day" request gets the input's key, and A1 checks that key. An LLM draft aggregates to the stated grain; a rule that compares the stated grain with the model key is not built.
