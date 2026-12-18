# Intent: keep the next-step buttons in view on long pages

- Date: 2026-12-18
- Owner: product owner for PRISM
- Status: approved 2026-12-18
- Ticket: none

## Problem
On file onboarding, Draft with AI runs for up to a minute. Its buttons and progress sit at the very end of the
page, so a person who scrolls up to read the profile cannot see whether drafting is still running or has failed.
On the spec editor, Save draft, Approve and Publish are only at the top of a long form, so every change ends with
a scroll back to the top.

## Outcome
The next-step buttons sit in a bar at the bottom of the window. On onboarding the bar sticks while the draft is
written and shows the progress, then the error if it fails. On the spec editor the bar always sticks and says what
stops the next step.

## Result checked on one real case
Onboard the synthetic payout sample, press Draft with AI, scroll up: the bar with "Drafting with AI…" stays at the
bottom until the editor opens. In the editor, scroll to Tests: Approve is still one click away.

## Constraints
- plain-language, thin-front-ends, tests-and-verify, decisions-log, company-free.
- No new dependency. Same look as the light theme (D137).

## Not in this intent
- The same bar on the model editor, run group editor and the other onboarding forms.

## Open questions
- none
