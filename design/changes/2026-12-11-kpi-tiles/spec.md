# Spec: coloured KPI tiles, and no stale UI after a pull

- Intent: `./intent.md` (approved 2026-12-11)
- Status: approved 2026-12-11
- Decisions: D138 (relies on D137)

## Design
- `web/src/index.css`: `--kpi-1..5` in light and dark; `.stat-card` picks `--stat` by `nth-child(5n + k)`,
  `data-tone` overrides; wash gradient and `::before` corner circle mixed in sRGB. `page.tsx` `StatCard` uses them.
- `prism/core/web_bundle.py`: `bundle_status(root)` and `warning(status)`. `prism serve` logs the warning.
  `prism/api/app.py` serves `index.html` with `Cache-Control: no-cache`.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | web/src newer than web/dist | bundle_status | stale, and the warning names the rebuild command |
| A2 | test (python) | a fresh build, no build, no web folder | bundle_status | no warning, not-built warning, not stale |
| A3 | test (python) | a built UI | GET a page | `Cache-Control: no-cache` |
| A4 | test (web) | the stylesheet | read | KPI accents per position, tone overrides, corner circle; accents at AA on cards in both themes |
| A5 | ui | Domains and domain pages, light and dark | look | four tiles in distinct accents with a corner circle; tone tiles use status colours |

## Tests to write first
- `tests/test_web_bundle.py`, `web/src/theme.test.ts` additions.

## Standards check
- tests-and-verify, thin-front-ends, decisions-log (D138), company-free.

## Risks and rollback
- A tile row that is not a set of siblings starts every tile on teal; acceptable.
- Rollback: revert the D138 commits.
