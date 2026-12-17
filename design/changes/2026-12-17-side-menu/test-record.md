# Test record: side menu works on laptop and phone; footer text is cut off

- Spec: `./spec.md`
- Commit: c29c53d on `feature/prism-side-menu` (tree clean)
- Where: Linux, Python 3.13.18, Node 22.23.5; local engine (`local_iceberg`); Chromium through Playwright
- Recorded by: verifier agent, 2026-12-17

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
The verifier did not re-run `make verify`. The session that started the verifier ran it on this same commit, and no
files changed since then. It reported:
```
RESULT: PASS
(3 not observed: Spark tests skipped, gitleaks missing, no .scrub-patterns)
```
The verifier did not see the full summary block, so it is not pasted here. Paste it from that run before the pull
request.

## How the app ran
- `cd web && npm run build` (vite, built in 3.07 s; only the usual "chunk larger than 500 kB" warning).
- `python -m prism --config <temp>/config.yaml serve --port 8010`. The temp config came from `config.example.yaml`,
  with landing, warehouse and the metadata database in a temp folder and `paths.specs` set to the repo's seeded
  `specs/`. `GET /api/health` returned `{"status":"ok","engine":"local_iceberg"}`.
- Signed in as the demo user "Data engineer". The server was stopped at the end.

## Acceptance lines
| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `pytest tests/test_navigation.py -v`: `test_sidebar_lists_each_systems_objects_by_name_with_health PASSED`, 12 passed in 2.37 s. In the running app, `GET /api/domains/finance_accounting/sidebar` lists `aps` with `objects: [{name: onetimetransaction, health: never_run}, {name: paninfo, health: never_run}]`. The counts match for every system: adyen 1, aps 2, bank_gateway 8, fin 1, treasury 1. |
| A2 | PASS | Vitest `src/sideMenu.test.tsx`: "groups the menu by work, with pages for all domains last and no Recent group (A2)", 8 of 8 passed. In the app, the group order on the object, Models, Activity and phone pages was `Source data, Build tables, Run and check, All domains`, and the menu had no Recent group. |
| A3 | PASS | Vitest: "opens the system of the open object, marks the object and links to the rest (A3)" passed. In the app, on `#/objects/finance_accounting/onetimetransaction/spec`, aps was open (`Hide objects in aps expanded=true`). The only marked link was `onetimetransaction` (`aria-current=page`) (01-object-page-laptop.png). The "See all N objects" link could not be checked in the app: no seeded system has more than 8 objects (bank_gateway has exactly 8). That part rests on the Vitest test only. |
| A4 | PASS | Vitest: "shows and hides a system's objects with its button, and remembers it (A4)" passed. In the app, clicking "Show objects in bank_gateway" listed its 8 objects (eft_bank_ack ... eft_return). Clicking "Hide objects in bank_gateway" then removed the list (0 lists left). |
| A5 | PASS | Vitest: "always shows Base, Master, Mart and Import existing job under Models (A5)" passed. In the app, Base 2, Master 1, Mart 0 and Import existing job showed under Models on the Models page (04-models-page.png), on the object page and on Activity log. `#/models/finance_accounting?layer=master` marked only Master. |
| A6 | PASS | Vitest: "puts All domains and New domain in the domain picker (A6)" passed. In the app, the picker menu read `Domains / finance_accounting 13 / All domains / New domain` (02-domain-picker.png). |
| A7 | PASS | Vitest: "lists recently opened objects of this domain, newest first, when nothing is typed (A7)" passed. In the app, paninfo was opened, then onetimetransaction. Ctrl K with the box empty then showed `RECENTLY OPENED: onetimetransaction (aps), paninfo (aps)` above `ACTIONS` (03-search-recent.png). |
| A8 | PASS | Vitest: "gives every menu link a tooltip (A8)" passed. In the app, all 22 links in the Catalog menu were hovered and each one showed a tooltip (0 without). Examples: "Open onetimetransaction: its spec, runs and tests" and "Build base, master and mart tables from datalake objects, with the agent, steps or SQL". |
| A9 | PASS (see note) | On a 1440x900 laptop and on an iPhone 14 (390x664, Open menu button), the layout follows layout A as written in the intent and D157: the domain picker, then Overview, Source data (the systems, APS open with the object marked, then Add source data), Build tables, Run and check, and All domains at the bottom. The footer is one line. The phone drawer's close button sits in the brand row without overlap. Screenshots: 01, 04, 05, 07. Note: the wireframe picture is not in the repo, so it was not compared with the screen, and "reads clearly" is a person's call. Both are NOT OBSERVED and go to the product owner (see below). |

Screenshots (deviceScaleFactor 2, PNG; outside the repo, so nothing to gitignore) are in `/mnt/project-files/side-menu/`:
`01-object-page-laptop.png`, `02-domain-picker.png`, `03-search-recent.png`, `04-models-page.png`,
`05-phone-menu.png`, `06-theme-light.png`, `06-theme-dark.png`, `07-menu-bottom-laptop.png` (the laptop menu
scrolled to the bottom).

## Also seen
- **The footer text is cut off.** At the 256 px menu width it reads "Local · local_iceberg · Synthetic ..."
  (text 210 px wide, box 199 px). Its tooltip only says "Engine: local_iceberg", so "Synthetic data" never shows
  in full. Laptop and phone both.
- **The menu scrolls on a 1440x900 laptop.** With APS open, the menu needs 993 px and has 731 px (923 px with every
  system closed). Lineage and the whole All domains group (Activity log, AI use, App logs, Settings) start below
  the fold, and Query data is cut at the fold edge (01). The `mt-auto` push to the bottom only shows when the menu
  fits. Scrolling the menu reaches them with no overlap (07). On the phone the drawer also scrolls (625 px shown).
- **The active marks were right on every page checked.** On the object page only the object is marked; the APS row
  is open but not marked. The system page marks the system row. Models marks Models, `?layer=master` marks Master
  and Activity marks Activity log. On Models, APS closes again, because it opened by itself and was not remembered.
- Every health dot was grey, because nothing has run in the throwaway warehouse (`never_run`). Health colours were
  not checked.
- Dark and light themes both read well; the menu looks the same in both (06).
- **Console.** One `401` on `/api/auth/me` before sign-in (expected). No errors after sign-in. The app log holds only
  the same 401 warnings.
- **The app log ignored the temp config.** It was written to the repo's `./logs/prism.log` (gitignored), not to the
  temp `logging.dir`. Nothing outside the gitignored folders changed.
- **A code comment is out of date** (found by reading the code; the running app was fine). The comment on
  `ModelLayerItems` in `AppShell.tsx` says the layers are "shown while a Models page is open", but they are always
  shown, as the spec asks.

## Not observed, and who checks it
- `make verify` summary block: reported by the session that started the verifier, not seen here -> developer,
  paste it into the pull request.
- Checks that `make verify` skipped: Spark tests, gitleaks and `make scrub` (no `.scrub-patterns`) -> developer,
  on the Windows laptop with Spark and Java, gitleaks installed and `.scrub-patterns` in place, before copying out.
- A3 "See all N objects" in the running app: the seeded data has no system with more than 8 objects -> developer,
  with a domain that has more than 8 objects in one system (Vitest covers it now).
- A9 compared with the layout A wireframe picture, and whether the menu "reads clearly" -> product owner, from the
  screenshots before merge.
