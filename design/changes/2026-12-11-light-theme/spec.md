# Spec: a light theme with clear borders and one palette

- Intent: `./intent.md` (approved 2026-12-11)
- Status: approved 2026-12-11
- Decisions: D137

## Design
- `web/src/index.css`: retuned light and dark tokens (navy text, steel-teal primary, tinted page, visible borders,
  status tones with soft fills); new tokens `--table-head`, `--table-head-foreground`, `--card-shadow`
  (`shadow-card`), `--header`; `.sidebar-scope` gives the sidebar navy values for the shared tokens in both themes.
- `ui/card`: `shadow-card`. `ui/badge`: every tone has a tinted border. `ui/table`: tinted header row, header text
  token, accent row hover, first and last cells padded like the card header (`first:pl-5 last:pr-5`).
  `DataTable`: header and hover tokens. `page.tsx` `StatCard`: KPI tile with a coloured top rule, soft wash, tinted
  icon chip and coloured value per tone. `AppShell`: sidebars in `.sidebar-scope`, active item has a teal inset
  rule, header bar uses `bg-header`.
- The request page's file tabs moved above its grid on the requests branch (PR 82), so the file card and the agent
  panel share a top edge; this change does not touch request page files.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (web) | the stylesheet | read | dark defines every light token |
| A2 | test (web) | light and dark tokens | compute WCAG contrast | text pairs (body, muted, primary, status on soft, table header) are at least 4.5 |
| A3 | test (web) | light tokens | compute contrast | border on card at least 1.35; card apart from page |
| A4 | test (web) | sidebar scope in light and dark | compute contrast | sidebar text at least 7, muted and teal at least 4.5 |
| A5 | test (web) | badge, card, table, AppShell | read | badges have borders, cards use `shadow-card`, tables use header tokens and card-aligned edge padding, both sidebars are scoped |
| A6 | ui | domains, domain, object, models, request pages | light and dark at 1680px | cards separate from the page, table headers tinted, pills bordered, sidebar navy, nothing unreadable |

## Tests to write first
- `web/src/theme.test.ts`.

## Standards check
- tests-and-verify: theme test, make verify. decisions-log: D137. thin-front-ends: UI only. company-free: own palette, no other product named.

## Risks and rollback
- Pages that set their own colours keep them; the sweep in A6 checks the main pages.
- Rollback: revert the D137 commits; no data or spec changes.
