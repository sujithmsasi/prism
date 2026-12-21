# Intent: a request's type sets its steps

- Date: 2026-12-20
- Owner: product owner for PRISM
- Status: approved 2026-12-20
- Ticket: none

## Problem
Every request went through all eight steps. A typo in a description waited for intent, spec and plan, and a
broken production load could not be fixed fast through a request at all.

## Outcome
- The raiser picks a type: New asset, Change, Minor fix or Emergency. The type sets the steps.
- A Minor fix that turns out to change logic, keys or columns moves up to Change by itself.
- An Emergency goes live after Verify and is reviewed by a lead within a set number of days.
- The admin or the data governance lead sets the types once, for everyone.

## Constraints
- plain-language, thin-front-ends, tests-and-verify, decisions-log, company-free. No new dependency.

## Not in this intent
- Steps chosen per team or per request. Asset locks (next slice).

## Open questions
- none
