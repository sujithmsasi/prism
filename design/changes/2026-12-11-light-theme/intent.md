# Intent: a light theme with clear borders and one palette

- Date: 2026-12-11
- Owner: data engineer in a domain team
- Status: approved 2026-12-11
- Ticket: none

## Problem
The light theme looked plain: the page and the cards were almost the same white, card borders were faint, the
sidebar blended into the page, and the bright blue accent sat oddly beside the green, amber and red status pills.
On the request page the file card and the agent panel started at different heights.

## Outcome
Cards stand apart from a soft tinted page with clear borders and a light shadow; one navy, steel-blue and teal
palette runs through buttons, tabs, table headers, KPI tiles and status pills; dark mode uses the same hues.

## Result checked on one real case
Domains, domain, object, models and a request page, in light and dark, at 1680px: cards read as separate panels,
table headers stand out, status pills have a border, and text keeps WCAG AA contrast.

## Constraints
- Shared tokens and components only, so pages built on other branches pick the theme up when merged.
- Company-free: no other product's name, logo or colours copied as a brand.
- tests-and-verify; UI only.

## Not in this intent
- A new logo or login page artwork.
- Control heights across every toolbar (inputs h-8, buttons h-9) and per-page layout changes.

## Open questions
- none
