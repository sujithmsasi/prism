# Intent: a Salesforce callback URL the org can save

- Date: 2026-12-09
- Owner: data engineer in a domain team
- Status: approved 2026-12-09
- Ticket: none

## Problem
Saving the external client app for PRISM fails with "Cannot be an HTTP URL: (http://127.0.0.1:8010/api/salesforce/oauth/callback)".
PRISM showed that URL because it was opened at 127.0.0.1, and Salesforce accepts plain http callbacks only for localhost.

## Outcome
The form shows, and PRISM sends, a callback URL Salesforce accepts, and Sign in with Salesforce finishes.

## Result checked on one real case
PRISM on port 8010 opened at `http://127.0.0.1:8010`: the form shows `http://localhost:8010/api/salesforce/oauth/callback`, and a demo
sign-in started there finishes on that callback.

## Constraints
- D111 (Sign in with Salesforce); company-free; tests-and-verify (failing test first).

## Not in this intent
- Serving PRISM over https.

## Open questions
- none
