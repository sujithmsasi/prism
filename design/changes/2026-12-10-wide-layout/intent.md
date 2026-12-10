# Intent: use wide displays, browse query tables by layer, show Salesforce objects in PRISM clearly

- Date: 2026-12-10
- Owner: data engineer in a domain team
- Status: approved 2026-12-10
- Ticket: none

## Problem
On a 34-inch display (3440px wide) every page sat in a 1440px column in the middle with wide empty margins, while tables
truncated object and column names. Query data listed every staging, datalake and base table in one flat list (51 tables
for the seeded domain, about a third without data), so finding a datalake table meant scrolling past staging. Connection
and objects showed the objects already imported as chips of object and API name, with no run state or links to act on.

## Outcome
Pages fill the window on wide displays, with a Centered choice for those who prefer it. The query table list picks or
collapses layers like a catalog browser and hides tables without data. The objects already in PRISM read as a table
with their Salesforce object, API, extract, health, last run and links.

## Result checked on one real case
The seeded finance_accounting domain at 3440x1440: domain overview and source system pages fill the width; Query data
opens with only the datalake expanded; the adyen Salesforce connection lists its imported objects as a table.

## Constraints
- D102, D124; tests-and-verify; company-free; thin-front-ends (UI only, no API change).

## Not in this intent
- Resizable or user-configured table columns; server-side table search.

## Open questions
- none
