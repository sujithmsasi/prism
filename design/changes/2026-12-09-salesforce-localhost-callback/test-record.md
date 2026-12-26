# Test record: a Salesforce callback URL the org can save

- Spec: `./spec.md`
- Commit: `1990aea` on `feature/prism-salesforce-localhost-callback`
- Where: Linux, Python 3.13, Node 22; Chromium through Playwright
- Recorded by: verifier, 2026-12-09

## make verify
```
PASS          python tests                       898 passed, 23 skipped [68s]
NOT OBSERVED  skipped python tests               23 skipped: 13 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'
PASS          web build (type check + bundle)     [9s]
PASS          web tests                          195 passed [10s]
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
| A1 | PASS | `test_a_loopback_address_becomes_localhost_because_salesforce_refuses_other_http_callbacks` (127.0.0.1, ::1, no port, localhost:5173); failed before the fix |
| A2 | PASS | `test_signing_in_from_127_0_0_1_completes_on_the_localhost_callback`; running app on port 8010 opened at 127.0.0.1: the login window came back on `localhost:8010`, the tab updated in 89 ms (heard the window, not the poll) and the window closed |
| A3 | PASS | `test_a_configured_https_callback_is_used_as_is` |
| A4 | PASS | `test_an_http_callback_on_another_host_is_flagged_on_the_form` |
| A5 | PASS | Running app at `http://127.0.0.1:8010`: the form reads "The app's callback URL must include http://localhost:8010/api/salesforce/oauth/callback"; no console errors |

## Not observed
- Saving the URL on a real org's external client app, and a real-org sign-in.
- Spark, boto3, anthropic and cfn-lint tests, gitleaks and `.scrub-patterns`, as in the summary.
