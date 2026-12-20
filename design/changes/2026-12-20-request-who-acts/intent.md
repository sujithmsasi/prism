# Intent: the right person builds a request and a different person reviews it

- Date: 2026-12-20
- Owner: product owner for PRISM
- Status: approved 2026-12-20
- Ticket: none

## Problem
A request made before engineers were named at Spec had nobody named for Plan, Build and Verify. The steward
accepted the plan, the build and Verify, sent Review's changes back to Build, rebuilt, verified, and named
themselves reviewer again. In a second request the steward corrected intent.md during Intent review; that counted
as writing the request, so the steward was hidden from the reviewer list and only an admin could approve.
Two changes asked at Review were also marked Not made, because the change text named the model and the check
looked for that name inside the SQL.

## Outcome
- The person who agrees the spec does not build it; whoever builds it does not review it.
- A steward who only corrected the wording can still review.
- An old request with no engineer waits until someone names one; Review's send-back goes to the engineer.
- A change that names the model it changes is not marked Not made for that reason.

## Constraints
- plain-language, thin-front-ends, tests-and-verify, decisions-log, company-free.
- No new dependency. Roles from directory groups are the next slice, not this one.

## Not in this intent
- Roles and directory groups, request types, asset locks, the one-pass agent review (later slices).

## Open questions
- none
