# Spec: wide tables stay inside the page

- Intent: `./intent.md` (approved 2026-12-10)
- Status: approved 2026-12-10
- Decisions: D133 (relies on D126)

## Design
- UI only. `index.css`: `.grid { grid-template-columns: minmax(0, 1fr) }` in the base layer. Arbitrary grid tracks
  use `minmax(0, …fr)` (ModelSteps, ModelDesigner, DomainRepoPublish, Workflows, ImportJobPage, ImportSources,
  NewDomainPage, LoginPage). `DataTable` wrapper `max-w-full`. `CardHeader` wraps. ModelSteps preview and step
  toolbars, QueryPage saved-queries and results headers, OnboardWizard source type cards and the object page's
  business rules wrap. QueryPage is a `@container/query`; its two-column layout starts at `@3xl/query`.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (web) | the stylesheet | read | `.grid` has one `minmax(0, 1fr)` column by default |
| A2 | test (web) | every component | scan arbitrary grid columns | no bare `fr` track |
| A3 | test (web) | ModelSteps and DataTable | read | the Steps grid uses `minmax(0,1fr)`; the table caps at `max-w-full` |
| A4 | ui | steps model, object page, query results, workflows, models, activity, logs, system, run groups, editor, settings, domains, onboarding | 3440, 1600 and 1280px; Full and Centered; Ask PRISM open and shut | no sideways page scroll; no element past the main area's right edge outside a scroll box |
| A5 | ui | the same pages and widths | look at every card header | header actions stay at the top right of the card; a header only wraps when its title and actions do not fit on one line |

## Tests to write first
- `web/src/layout.test.ts` (fails on the base branch, passes with the fix).

## Standards check
- tests-and-verify: guard test first, make verify. decisions-log: D133. thin-front-ends: UI only.

## Risks and rollback
- A grid that relied on an implicit content-sized column now shrinks; A4 and A5 check the swept pages.
- Rollback: revert the D133 commits; no data or spec changes.
