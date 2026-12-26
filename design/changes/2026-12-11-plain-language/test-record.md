# Test record: plain English on every screen

- Commit: df61a67 (branch feature/prism-plain-language, base b94ed4e)
- Date: 2026-12-11

## make verify
```
PRISM verify summary: commit df61a67, Linux, Python 3.13.18, Node v22.23.5
PASS          python tests                       1076 passed, 27 skipped
NOT OBSERVED  skipped python tests               27 skipped (PySpark, cfn-lint, boto3, anthropic, grpc not installed)
PASS          web build (type check + bundle)
PASS          web tests                          296 passed
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file in this checkout
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
RESULT: PASS (3 not observed)
```

## Acceptance
| # | Result | Evidence |
|---|---|---|
| A1 | PASS | `tests/test_plain_language.py::test_no_screen_or_error_message_adds_long_sentences_or_hard_words`; baseline holds only RequestPage.tsx: 2 |
| A2 | PASS | `tests/test_plain_language.py` checker cases |
| A3 | PASS | `tests/test_plain_language.py::test_every_llm_call_carries_the_writing_rules` |
| A4 | PASS | `web/src/format.test.ts` "says errors in plain words" |
| A5 | PASS | `web/src/pages/requests.test.tsx` "Send back to Build asks for plain words" |
| A6 | PASS | Playwright screenshots (1440x1000, scale 2) of a request in Verify with Send back open, Requests and the onboarding wizard, checked by eye |

## Not observed
- A reply from a live LLM with the writing rules: no model key in this environment. The rules reaching the
  system prompt is tested (A3); how well a model follows them is not.
