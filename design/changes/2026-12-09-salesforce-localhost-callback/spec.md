# Spec: a Salesforce callback URL the org can save

- Intent: `./intent.md` (approved 2026-12-09)
- Status: approved 2026-12-09
- Decisions: D119 (adds); relies on D111

## Design
- `salesforce_source.redirect_uri`: config `salesforce.oauth.redirect_uri` wins; else the request's base URL with a loopback host
  (`127.0.0.1`, `::1`, `0.0.0.0`) written as `localhost`, same scheme and port. `sign_in_setup` adds `callback_warning` for an http
  callback on another host.
- Callback page posts to its own origin and, on localhost, to the `127.0.0.1` origin of the same port; the UI accepts both (`sameApp`).
- UI: the form shows the warning when there is one.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | PRISM opened at `http://127.0.0.1:8010` or `http://[::1]:8010` | open the form, start a sign-in | callback `http://localhost:8010/api/salesforce/oauth/callback`, no warning |
| A2 | test | A1 on the demo org | allow in the window | the sign-in finishes on the localhost callback and the page tells a 127.0.0.1 tab |
| A3 | test | `salesforce.oauth.redirect_uri` set to an https URL | open the form | that URL, no warning |
| A4 | test | PRISM reached as `http://prism-box:8000` | open the form | a warning naming localhost and `redirect_uri` |
| A5 | ui | the running app opened at 127.0.0.1 | Connection and objects | the form shows the localhost callback URL |

## Tests to write first
- A1 to A4: `tests/test_salesforce_sign_in.py`; `sameApp` in `web/src/pages/salesforce.test.tsx`.
