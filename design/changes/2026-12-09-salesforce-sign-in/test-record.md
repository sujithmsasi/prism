# Test record: Sign in with Salesforce and encrypted connection secrets

- Spec: `./spec.md`
- Commit: `59ee94f` on `feature/prism-salesforce-signin` (this record is committed on top, unchanged code)
- Where: Linux, Python 3.13, Node 22; local engine; Chromium through Playwright for the UI lines
- Recorded by: verifier, 2026-12-09

## make verify
```
PASS          python tests                       785 passed, 21 skipped [53s]
NOT OBSERVED  skipped python tests               21 skipped: 13 x Spark engine not available: PySpark is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'; 2 x cfn-lint is not installed
PASS          web build (type check + bundle)     [10s]
PASS          web tests                          166 passed [9s]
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
| A1 | PASS | Running app: new system `crm` (Salesforce), Connection and objects shows "Sign in with Salesforce (browser) (recommended)", the callback URL `http://localhost:8765/api/salesforce/oauth/callback`, and the button disabled with "Still needed: instance URL"; Vitest "asks for the sign-in first" |
| A2 | PASS | Running app: typed `mock://demo-org`, Sign in with Salesforce opened the stand-in login window, Allow; the card showed "Sign in with Salesforce (browser) as demo.user@example.com", "From PRISM's encrypted store", "Signed in with the saved refresh token (demo.user@example.com): 7 queryable objects (API v68.0)" and the objects list; no console errors; Vitest "signs in with Salesforce in a window" |
| A3 | PASS | `test_sign_in_through_the_api_saves_an_encrypted_refresh_token_connection`; after the UI walk, `grep 5Aep` found nothing in `warehouse/_prism/secrets.db`, `.env` or the app log |
| A4 | PASS | `test_code_exchange_refuses_a_wrong_verifier_redirect_or_client`, `test_a_code_works_once` |
| A5 | PASS | `test_access_denied_in_the_window_is_reported`, `test_unknown_or_expired_state_fails_without_saving` |
| A6 | PASS | `test_start_needs_a_consumer_key_for_a_real_org` |
| A7 | PASS | `test_a_connection_in_env_is_still_read_and_moves_into_the_store_on_save` |
| A8 | PASS | `test_a_lost_or_other_key_says_sign_in_again`, `test_a_store_that_cannot_decrypt_shows_on_the_form_instead_of_failing` |
| A9 | PASS | `test_the_callback_is_refused_from_another_machine` (start, callback and the stand-in page) |
| A10 | PASS | Running app at 1024 and 1280 px: no badge's right edge past the card (measured), screenshot checked; Vitest `objectPage.test.tsx` failed before the fix and passes after |

Reviewer findings fixed before this record: the stand-in login page now answers only for a pending demo sign-in and links only to its own callback (`test_the_demo_login_page_links_only_to_a_pending_demo_sign_ins_own_callback`); a sign-in keeps nothing from the previous connection; another app's key goes out with its own secret only; an unexpected failure ends the sign-in; a bad key is a 422; the identity URL must be on the org's host; sign-in pages send no-store, DENY framing and a strict CSP.

## Not observed
- A real Salesforce org: the flow ran only against the stand-in org. A Developer Edition org with an external client app (callback URL as above, PKCE, `refresh_token` scope) is the next check.
- Windows: the key file under `%APPDATA%\prism` was not seen on Windows.
- Spark, boto3, anthropic and cfn-lint tests, gitleaks and `.scrub-patterns`, as in the summary.
