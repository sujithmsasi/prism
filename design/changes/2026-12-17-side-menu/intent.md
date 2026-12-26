# Intent: a side menu grouped by the work people do

- Date: 2026-12-17
- Owner: product owner for PRISM
- Status: approved 2026-12-17 (layout A of the two wireframes)
- Ticket: none

## Problem
The side menu grew one item at a time. Logs for all domains sit at the top, above the domain's daily work. A
Recent list repeats objects that are already one click away and changes with every page opened. One Build group
mixes building, running and checking (eight items). New domain, a one-time admin task, sits in the daily list.
Objects are not in the menu at all, so reaching one always goes through its source system page.

## Outcome
The menu follows the work in order, inside the chosen domain: Overview, Source data (each source system opens to
show its objects, then Add source data), Build tables (Requests, Models with Base, Master, Mart and Import
existing job), Run and check (Run groups, Workflows, Query data, Lineage). Pages that cover all domains (Activity
log, AI use, App logs, Settings) sit together at the bottom. All domains and New domain move into the domain
picker. Recent leaves the menu; the search box lists recently opened objects when it is empty.

## Result checked on one real case
In the seeded finance domain, opening an APS object shows APS open in the menu with that object marked, Models
shows its three layers, and the search box opened with nothing typed lists that object under Recently opened.

## Constraints
- plain-language, thin-front-ends, tests-and-verify, decisions-log, company-free.
- No new dependency. The sidebar call still opens no tables (D108).
- Same look as the light theme refresh (D137); only order, grouping and labels change.

## Not in this intent
- A Pinned list (starred objects and models); it can be added later.
- An icon bar with a side panel (layout B).

## Open questions
- none
