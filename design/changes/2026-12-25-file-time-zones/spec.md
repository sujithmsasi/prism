# Spec: times in a file are right, and the next file is found

- Intent: `./intent.md` (approved 2026-12-25)
- Status: draft (reviewed with the pull request)
- Decisions: D220; relies on D29, D106, D130

## Design
- Spec fields: none new. `time_zone_from` exists since the first specs.
- Core: `prism/core/types.py` knows the common zone codes and offsets such as `+02:00`. `prism/core/onboard.py` links a
  time column to its time zone column, and finds dates and ids in file names. `prism/core/ai_draft.py` keeps the link
  when the AI renames a column. `prism/core/catalog.classify_change` counts a change of the link as breaking.
- UI: a "time zone" choice under the type of each time column, and a note when a time zone column is not used.
- Engines: both get typed rows from `prism/core/staging.py`, so nothing changes in them.

## Acceptance

| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | a file with `Booking Date` and `TimeZone` | the draft is made and the file loads | 13:00 CET is stored as 12:00 UTC, 13:00 CEST as 11:00 UTC |
| A2 | test | an AI draft that renames both columns | the draft is merged | the time still points to its time zone column |
| A3 | test | codes such as `CEST`, `PDT`, `BST` | a time is read | the UTC time is right; `IST` stops with a clear message |
| A4 | test | file names with `2023_08_08`, a date range or an id | the pattern is suggested | the next file matches |
| A5 | ui | the draft of A1 | the editor opens | the time zone choice shows `time_zone`, and can be changed and saved |
| A6 | ui | a live spec whose time ignores `time_zone` | the editor opens | a note says so; the change is marked breaking and says that loaded rows keep their time |

## Tests to write first
- `tests/test_file_time_zones.py`, `web/src/editor/model.test.ts`, `web/src/editor/timeZone.test.tsx`

## Standards check
- data-standards: times are stored in UTC, and amounts and names do not change.
- specs-from-the-ui: `time_zone_from` had no place in the form until now. Child tables of JSON files are still open.
- plain-language: the choice, the note and the messages pass the scanner.
- tests-and-verify: the prompt of the AI draft does not change. PRISM only puts its own link back into the answer.
- decisions-log: D220, because D214 to D219 are taken by open pull requests.

## Risks and rollback
A live spec does not change by itself. A new draft can now stop on a zone code that PRISM does not know. Before, it stored
a wrong time. LUMEN reads the zone codes with its own code, so it needs the same list before such a file loads in AWS.

## Not in this spec
A fixed time zone for a file without a time zone column, and a repair of rows that are already loaded.
