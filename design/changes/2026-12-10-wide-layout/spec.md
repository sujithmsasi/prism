# Spec: full-width pages, query tables by layer, Salesforce objects table

- Intent: `./intent.md` (approved 2026-12-10)
- Status: approved 2026-12-10
- Decisions: D126 (relies on D102, D124)

## Design
- Spec fields: none.
- Core, API and CLI: none; the UI uses the existing query tables and source system responses.
- UI:
  - `components/layout/AppShell.tsx`: `mainClass(width)`; main is `w-full` with no maximum by default; Theme and layout
    menu adds Page width (Full width, Centered), kept under `prism.layout.width` by `lib/persist.ts` `usePersisted`.
  - `index.css`: `--breakpoint-3xl: 120rem`; more grid columns at 3xl on DomainsPage, DomainHome, SourceSystemPage
    methods and OnboardWizard source types. Settings, Logging and domain repositories keep a max width, left-aligned.
  - `pages/QueryPage.tsx`: `browserLayers(tables, filter, database, hideEmpty)`; TableBrowser gets a Database picker,
    collapsible layer sections (datalake or `params.layer` open by default, kept per domain), Hide tables without data
    (default on, off when nothing has data), a hide-list button; grid column 300px, 360px from 2xl.
  - `pages/SalesforceSource.tsx`: `InPrismObjects` table replaces the chips; `SF_API_LABEL`, `sfExtractLabel`.
- Engines: unchanged.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (web) | any page | render the shell | main has no max width; Centered from the theme menu adds the 1440px column and is kept |
| A2 | test (web) | tables in staging, datalake, base | open Query data | layers in order, only datalake open, tables without data hidden with a count |
| A3 | test (web) | A2 | expand, collapse, untick Hide, pick a database, type a filter | lists change accordingly; a filter opens every layer with a match |
| A4 | test (web) | link with layer=staging | open | staging open, datalake closed |
| A5 | test (web) | A2 | hide the list, show it | the list goes and comes back, kept |
| A6 | test (web) | no table has data | open | every table of the open layer shows with the hint |
| A7 | test (web) | two Salesforce objects in PRISM | open Connection and objects | a table with object, Salesforce object, API, extract, health, last run, rows, Open and Edit spec |
| A8 | ui | the running app at 3440x1440 | domain overview, Query data, Salesforce Connection and objects | full width; layers collapsed; objects table |

## Tests to write first
- A1-A7: `web/src/pages/wideLayout.test.tsx`; `web/src/pages/query.test.tsx` updated for the hidden empty table.

## Standards check
- thin-front-ends: UI only. tests-and-verify: Vitest for each line, make verify. decisions-log: D126 with Why and
  Revisit if. company-free: synthetic names only.

## Risks and rollback
- Very wide tables can stretch short columns; Centered restores the old column without a code change.
