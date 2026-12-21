# Intent: who may do each request step comes from directory groups

- Date: 2026-12-20
- Owner: product owner for PRISM
- Status: approved 2026-12-20
- Ticket: none

## Problem
Anyone signed in could be named on any request step. In one request no steward was in the list, so the admin
approved it. PRISM had no idea of a lead, a product owner or a data scientist, and nothing tied a person to the
groups the company directory keeps. After approval the reviewer published the model, not the engineer who owns
the delivery.

## Outcome
- Each step is open only to the role that owns it, checked in core on every action, not only in the picker.
- Roles come from directory groups. Until the IS team creates the real groups, PRISM ships a mock directory with
  made-up employee ids, so the locks can be tried now.
- Settings > Access shows the roles, what each may do, the groups PRISM proposes, and exports them for IS.
- The area lead accepts intent, spec and Review. The engineer (or data scientist for mart) builds and makes it
  live after approval, and can hand that to another engineer.
- The admin changes who a step is with but cannot accept or approve.

## Constraints
- plain-language, thin-front-ends, tests-and-verify, decisions-log, company-free.
- No new dependency (the real directory connection needs one and waits for an OK).
- Real employee ids never go in the repo; mock ids are made up.
- The PRISM sign-in users stay as the default people source, with the old rules.

## Not in this intent
- Request types (New asset, Change, Minor fix, Emergency): the next slice.
- Asset locks: the slice after that.
- A real directory connection (Entra ID or LDAP).

## Open questions
- One set of groups for all domains, or per domain? Built per domain for the domain roles, all domains for admin,
  governance lead and viewer.
