# Intent: coloured KPI tiles, and no stale UI after a pull

- Date: 2026-12-11
- Owner: data engineer in a domain team
- Status: approved 2026-12-11
- Ticket: none

## Problem
After pulling the D137 theme, the app still showed the old colours: `prism serve` serves the last build in
`web/dist`, and nothing said it was out of date. The KPI tiles were all one colour, with no corner accent.

## Outcome
Each KPI tile in a row has its own accent with a soft corner circle; starting PRISM on an old build says so and names
the rebuild command, and a rebuild shows on the next page load.

## Result checked on one real case
The Domains and domain pages in light and dark: four tiles in four accents; `prism serve` after touching a UI file
logs the warning; the index page answers with `Cache-Control: no-cache`.

## Constraints
- D137; tests-and-verify; thin-front-ends (the check lives in `prism/core`).

## Not in this intent
- Building the UI automatically on serve.

## Open questions
- none
