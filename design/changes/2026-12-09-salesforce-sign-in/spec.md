# Spec: Sign in with Salesforce and encrypted connection secrets

- Intent: `./intent.md` (approved 2026-12-09)
- Status: approved 2026-12-09
- Decisions: D111 (adds); relies on D49, D86, D89, D110

## Design
- Connector: `auth.pkce_pair`, `authorize_url`, `code_request`, web-server error hints; `client.exchange_code`
  (code to refresh token, username from the identity URL); `mock_org.authorize` and the `authorization_code`
  grant (checks the PKCE verifier, the redirect URI and single use).
- Core: `salesforce_source.oauth_config`, `sign_in_setup`, `start_sign_in`, `finish_sign_in`, `sign_in_status`,
  `demo_authorize`; pending sign-ins in memory, ten minutes. `secret_store` (Fernet in
  `warehouse/_prism/secrets.db`, key from `PRISM_SECRET_KEY` or a key file in the user's settings folder);
  `read_secret` and `write_secret` use it, falling back to the environment and `.env`.
- Config: `salesforce.oauth.client_id`, `client_secret_env`, `redirect_uri`, `scope`.
- API: `GET|POST /api/domains/{d}/systems/{s}/salesforce/sign-in`, `GET /api/salesforce/oauth/callback` (HTML,
  posts back to the opener and closes), `GET /api/salesforce/oauth/status/{state}`,
  `GET /api/salesforce/oauth/demo-login` (stand-in login page). Start and callback only from this machine.
- UI: Sign in with Salesforce is the default flow: instance URL, Advanced (another key, consumer secret, pasted
  refresh token), the callback URL to put on the app, a waiting state, failures. Object page badges wrap.
- Dependency: `cryptography` moves to core; `salesforce-jwt` stays as an empty extra.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | ui | a new system `crm` (Salesforce), no connection | open Connection and objects | the form defaults to Sign in with Salesforce, shows the callback URL, and the button waits for an instance URL |
| A2 | ui | A1 | type `mock://demo-org`, Sign in with Salesforce, Allow in the window | the window closes, the card shows "as demo.user@example.com" and "From PRISM's encrypted store", the test banner and the objects list |
| A3 | test | A2 | read `warehouse/_prism/secrets.db` and `.env` | no refresh token in either file in clear text; the store decrypts it |
| A4 | test | a wrong PKCE verifier, redirect URI or consumer key, or a code used twice | exchange the code | refused, with a message naming what to fix |
| A5 | test | the window returns `access_denied`, or an unknown state | the callback | "did not finish" and nothing saved |
| A6 | test | a real org URL and no consumer key in config | start | the message names `salesforce.oauth.client_id` |
| A7 | test | a connection in `.env` from D110 | save the form | it moves into the store and leaves `.env` |
| A8 | test | the key is lost or replaced | open the form | "sign in to the connection again", no crash |
| A9 | test | another machine | call start or the callback | 403 |
| A10 | ui | an object with five key columns | open its page at 1024 and 1280 px | the Key and base badges stay inside the card |

## Tests to write first
- A3 to A9: `tests/test_salesforce_sign_in.py`; A1, A2 screen: `web/src/pages/salesforce.test.tsx`.

## Standards check
- deploy-through-iris: no AWS call; the doc designs the deployment's part.
- thin-front-ends: routes call `salesforce_source`; the two small HTML pages are presentation only.
- company-free, tests-and-verify, git-workflow.

## Risks and rollback
The key file is new state outside the repo; losing it means signing in again. Rollback: revert the branch; a
connection saved in the store is then not read, so re-enter it in `.env`.

## Not in this spec
The connections stack and the per-environment sign-in (next slice); JDBC connection URLs in the store.
