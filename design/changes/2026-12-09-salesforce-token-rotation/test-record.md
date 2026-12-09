# Test record: keep rotated Salesforce refresh tokens

- Spec: `./spec.md`
- Commit: the branch head of `feature/prism-salesforce-token-rotation`
- Where: Linux, Python 3.13, Node 22
- Recorded by: verifier, 2026-12-09

## make verify
```
PASS          python tests                       932 passed, 23 skipped [61s]
NOT OBSERVED  skipped python tests               23 skipped: 13 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'
PASS          web build (type check + bundle)     [9s]
PASS          web tests                          198 passed [10s]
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
| A1 | PASS | `test_a_rotated_refresh_token_is_used_for_the_next_sign_in_and_handed_back` |
| A2 | PASS | `test_another_session_holding_the_old_token_follows_the_rotation` |
| A3 | PASS | `test_parallel_renewals_never_spend_the_same_refresh_token_twice` |
| A4 | PASS | `test_a_refused_call_uses_the_token_another_session_already_renewed` |
| A5 | PASS | `test_runs_save_the_rotated_refresh_token_so_a_restart_still_signs_in` |
| A6 | PASS | `test_a_newer_sign_in_is_not_overwritten_by_a_late_rotation` |

Five of the six tests failed before the fix (commit "Add failing tests for Salesforce refresh token rotation"); the parallel test passed by chance without rotation being saved.

## Not observed
- A real org with rotation on: the cloud container has no signed-in org.
