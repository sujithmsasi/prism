# Intent: a Salesforce sign-in that keeps working when the app rotates refresh tokens

- Date: 2026-12-09
- Owner: data engineer in a domain team
- Status: approved 2026-12-09
- Ticket: none

## Problem
About 90 minutes after Sign in with Salesforce on a real org, Run now fails with `invalid_grant: expired access/refresh token`.
With refresh token rotation on the app, every refresh returns a new refresh token and revokes the one used. PRISM ignored
the new token and kept the old one in memory and in its store, so the next sign-in (session timeout or restart) failed.
Two runs refreshing at the same time could also spend the same token.

## Outcome
After one sign-in, runs keep signing in across session timeouts, restarts and parallel runs, whether rotation is on or off.

## Result checked on one real case
The demo org with rotation on: a run, a simulated restart, and a second run all sign in, and the stored connection holds the newest token.

## Constraints
- D111 (Sign in with Salesforce, encrypted store); tests-and-verify (failing test first); company-free.

## Not in this intent
- Writing rotated tokens back to Secrets Manager (LUMEN's runtime and the deployment, D111).

## Open questions
- none
