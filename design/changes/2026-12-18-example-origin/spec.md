# Spec: who wrote each worked example

- Intent: `./intent.md` (approved 2026-12-18)
- Status: approved 2026-12-18
- Decisions: D162

## Design
- `prism/core/model_spec.ModelExample`: `written_by` (`agent`, `person` or blank = not recorded) and `read_by`;
  `independent()` is true for a person's example or a read one.
- `request_delivery.draft_examples`: drops any `written_by`/`read_by` the agent sends and sets `written_by: agent`.
- `request_delivery._run_checks`: a passed line whose result rests on examples, all of them the agent's (or not
  recorded) and unread, gets `agent_only` and a plain note; `verify` adds their rows as `agent_examples`;
  `test_record` lists those lines; `tests_for_build` carries both fields.
- `change_requests.read_example` + `POST /api/domains/{d}/requests/{id}/examples/{name}/read` (Verify only): sets
  `read_by` to the signed-in person, records `read_example` on the timeline, runs Verify again.
- `modelling.save_model_from_client` (the `PUT .../models/{model}` route): keeps an example's marks only when its
  name and rows match the stored model; drops them otherwise.
- `RequestPage`: agent-only lines stay in the open list with their rows and an I read it button; the next step
  asks to read them; the tests table says who wrote each example.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | an example | validated | `written_by` is agent, person or blank; read or person-written counts as independent |
| A2 | test | Write example tests | the agent answers | the saved example has `written_by: agent` |
| A3 | test | the agent's reply claims `written_by: person`, `read_by` | saved | both are replaced: agent, unread |
| A4 | test | a line only that example checks | Verify | PASS with `agent_only`, the note, the rows; the test record lists it |
| A5 | test | the same line | a steward presses I read it | the mark goes, `read_by` is kept, the timeline says so; a second read is refused |
| A6 | test | an unknown example | read | not found |
| A7 | test | a rebuild | examples kept | both fields stay |
| A8 | test | the build's tests list | example rows | carry `written_by` and `read_by` |
| A9 | test | a person's example; one not recorded | Verify | no mark; marked |
| A10 | test | the API | read twice | 200, then 409 |
| A12 | test | a Models page or API save | it sends forged, changed or copied marks | same rows keep the stored marks; others lose them |
| A11 | test (web) | Verify with an agent-only line | render, press I read it | next step asks to read; rows show; the read call is made |

## Tests to write first
- `tests/test_example_origin.py` (A1-A10), `web/src/pages/requests.test.tsx` (A11).

## Standards check
- decisions-log (D162), plain-language (note, next step, button), thin-front-ends (route calls core),
  specs-from-the-ui (fields set by core and the UI, not typed in YAML), tests-and-verify, company-free.

## Risks and rollback
- Examples written before this change show "writer not recorded" and count as the agent's until read.
- The published model YAML now carries the two fields under `tests.examples`; a reader that forbids unknown
  fields (older PRISM, or LUMEN if it parses examples) must accept them.
- Rollback: revert the D162 commits, then save each model that has the fields once, so older code can read it.
