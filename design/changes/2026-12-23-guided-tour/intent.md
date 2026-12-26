# Intent: a first-time viewer understands PRISM in three minutes

- Date: 2026-12-23
- Owner: product owner for PRISM
- Status: draft (reviewed with the pull request)
- Ticket: none

## Problem
PRISM has more than twenty pages. A person who opens it for the first time sees a menu and tables, but not the path
from a source file to a published table. Today somebody must sit beside them and explain it.

## Outcome
A link in PRISM starts a short guided tour over the real pages. A new viewer follows one path from data in to a
published table, alone, and can leave or start again at any time.

## Result checked on one real case
On the seeded finance domain, a read-only viewer opens `#/tour`, signs in, presses Next through every stop and
Finish at the end. Nothing in the workspace changes.

## Constraints
- plain-language, thin-front-ends, tests-and-verify, decisions-log, company-free.
- No new dependency. No AI connection and no loaded data needed.

## Not in this intent
- A tour that performs the steps (a guided practice).
- Separate tours for each role.
- Starting the tour by itself at the first sign-in.

## Open questions
- none
