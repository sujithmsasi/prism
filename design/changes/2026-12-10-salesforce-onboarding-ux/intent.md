# Intent: onboard Salesforce objects from the org, and from more than one org

- Date: 2026-12-10
- Owner: data engineer in a domain team
- Status: approved 2026-12-10
- Ticket: none

## Problem
New object for a Salesforce API looked like file upload: a typed object name, a Columns box and "Profile a sample file". Extract offered
only "Full", although Run now pulls the whole object first and then only changes. Connection and objects listed about 1,460 org objects in
one endless list on every visit. A system whose data sits in two orgs had no way to keep both connections.

## Outcome
A person picks the object from the org, sees the extract strategy in plain words, browses the org's objects a page at a time when they
ask, and keeps several named connections on one system, choosing one per object.

## Result checked on one real case
The demo org: New object fetches the objects, picking LeadStatus names it lead_status and drafts it from the describe; Connection and
objects shows the objects in PRISM, then 50 org objects a page after Browse; a second connection signed in to the demo org imports
Account again as a separate object.

## Constraints
- D110, D111, D120, D123; specs-from-the-ui; tests-and-verify; company-free.

## Not in this intent
- Connections that differ by environment inside PRISM (each environment's secret already does that, D111).

## Open questions
- none
