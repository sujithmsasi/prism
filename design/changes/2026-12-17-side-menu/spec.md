# Spec: a side menu grouped by the work people do

- Intent: `./intent.md` (approved 2026-12-17)
- Status: approved 2026-12-17
- Decisions: D157

## Design
- `prism/core/navigation.sidebar`: each source system also lists its objects (`objects`: name and health, sorted
  by name), from the same summaries it already reads without opening tables.
- `web/src/components/layout/AppShell.tsx`, `Sidebar`, top to bottom:
  - Domain picker. Its menu lists the domains, then "All domains" and "New domain".
  - Overview.
  - Source data: one row per source system (link to its page, object count, health dot) with a button that shows
    or hides its objects. The system of the open object or system page is open by itself; the others remember
    being opened in this browser. An open system shows up to 8 objects (always including the open one) and a
    "See all N objects" link when it has more. Then "Add source data" (onboarding).
  - Build tables: Requests (open count), Models (total), always followed by Base, Master, Mart and Import existing
    job.
  - Run and check: Run groups, Workflows, Query data, Lineage (Soon).
  - All domains (pushed to the bottom of the menu): Activity log, AI use, App logs, Settings.
  - Footer: one line with the local environment, engine and "Synthetic data".
- Recent leaves the menu. `CommandPalette` shows a "Recently opened" group (the last 5 objects of this browser)
  above the actions when nothing is typed.
- Every menu link keeps a tooltip (D132); new ones join `NAV_TIPS`.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | the seeded domain | sidebar | each system lists its objects by name with health; still no table opened |
| A2 | test (web) | the menu on any domain page | render | groups in order: Source data, Build tables, Run and check, All domains; no Recent group |
| A3 | test (web) | an object page of a system with more than 8 objects | render | that system is open, the object is marked, and "See all N objects" links to the system page |
| A4 | test (web) | a closed system, and the open page's system | click its show or hide button | its objects show or hide, and stay that way |
| A5 | test (web) | any Models or non-Models page | render | Base, Master, Mart and Import existing job show under Models |
| A6 | test (web) | the domain picker | open | it offers All domains and New domain |
| A7 | test (web) | the search box with nothing typed and objects opened before | open | a Recently opened group lists them, newest first |
| A8 | test (web) | every link in the menu | render | each has a tooltip |
| A9 | ui | the seeded finance domain at 1440x900 and on an iPhone 14 (menu drawer open) | open an aps object | aps is open with that object marked; the group labels read Source data, Build tables, Run and check, All domains in that order; Base, Master and Mart show under Models; the footer reads "Local · Synthetic data" on one line; Hide on aps closes its list |

## Tests to write first
- `tests/test_navigation.py` (A1); `web/src/sideMenu.test.tsx` (A2-A8).

## Standards check
- decisions-log (D157), plain-language (labels), thin-front-ends (data from the existing sidebar call),
  tests-and-verify, company-free.

## Risks and rollback
- A domain with hundreds of objects makes the sidebar reply bigger; names and health only, and the menu shows 8.
- People used to Recent find it in the search box; the search button is on every page.
- Rollback: revert the D157 commits; the sidebar's `objects` field is ignored by older pages.
