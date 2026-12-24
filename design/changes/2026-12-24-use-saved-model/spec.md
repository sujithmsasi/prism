# Spec: go on from a model a person fixed, without a new agent build

- Intent: `./intent.md` (approved 2026-12-24)
- Status: draft; reviewed with the pull request
- Decisions: adds D206; builds on D168, D172 and D197

## Design
- Spec fields: none.
- Core (`prism/core/change_requests.py`):
  - `use_saved_model`: at Build it runs `refresh_report`, at Verify it runs `rerun_verify`. No agent build.
  - `refresh_report` also looks at the open review points again when the model changed since the last look
    (`_recheck_points`). Points from PRISM's rules are worked out again. For points from the agent, one AI call reads the
    changed lines and says which are fixed. PRISM closes a point only when a changed line has a name from that point.
    With no AI answer, the points stay open. A point a person already decided is not touched.
  - `_build_turn` keeps the draft it replaces as the "earlier" copy (D197) when the agent changed the SQL.
  - `get_request` gives `saved_model` (was the draft edited, and is that edit in the request yet) and `queued_build` (will
    the queued changes start an agent build).
- API: `POST /api/domains/{domain}/requests/{id}/use-model`.
- UI: the button on the model page; a note on the request at Build and Verify; a question before an agent build that can
  change a person's edits; a busy text that says what runs; plain words when the AI's answer was not used.
- Engines: no change.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | ui, test | a request at Build, and its model edited and saved on the model page | "Use this model in REQ-n" is pressed | the request opens with the edit in it, no agent build ran, and the draft on disk is the same |
| A2 | ui, test | the same request at Verify | the button is pressed | the checks run again on the edited model |
| A3 | ui, test | unsaved changes on the model page | the page shows | the button is off, and the page says to save the draft first |
| A4 | test | two open agent points, and an edit that fixes one | Refresh | the fixed one is closed by PRISM with the reason, the other stays open |
| A5 | test | the AI says a point is fixed, but no changed line has a name from it | Refresh | the point stays open |
| A6 | test | no AI, or an answer that cannot be read | Refresh | every open agent point stays open, and the page says why |
| A7 | test | a queued change for a point the edit fixed | Refresh | the point is closed, and the change is not queued any more |
| A8 | test | a point PRISM closed | Undo; or the request reaches Review | it is open again; the reviewer sees which points PRISM closed |
| A9 | ui, test | a model a person edited, and an agent build about to start (Build, Verify, Review, or accepting a new plan) | the build button is pressed | PRISM asks first; "Keep my model" starts nothing |
| A10 | test | the agent build changes the SQL | it ends | the earlier model is kept beside the draft, also after a second try or a second agent build, and the page says how to bring it back |
| A11 | test | the AI's answer is too long, or the AI cannot be reached | an agent build ends | the page says that the SQL was not changed, and why |
| A12 | ui, test | Refresh, Mark build ready, or an agent build runs | the page waits | the text says what runs; only an agent build says that the agent builds |
| A13 | test | a signed-in person who is not named on the stage | Refresh | it is refused, and nothing changes |
| A14 | test | an edit saved at Verify, then another action there (a line confirmed) | an agent build is about to start | PRISM still asks first, and build.md names the engineer for the edit |
| A15 | ui, test | a saved model that does not build | Refresh | the page says so, and does not say to press Mark build ready |

## Tests to write first
- A1, A2, A4 to A8, A10, A11, A13 to A15: `tests/test_use_saved_model.py`
- A1, A3: `web/src/pages/models.test.tsx`. A9 to A12, A15: `web/src/pages/requests.test.tsx`

## Standards check
- thin-front-ends: core decides what is edited, fixed and queued. The pages show it.
- plain-language: "saved model", "agent build". No word like draft diff or rebase.
- decisions-log: D206. D204 and D205 are on open branches.

## Risks and rollback
- The AI can say that a point is fixed when it is not. PRISM asks for a changed line about that point, Undo opens it
  again, and the reviewer sees the list of closed points.
- Refresh takes longer, because of one AI call. It runs only when the model changed since the last look.
- To undo: revert the pull request. Old requests load, as every new field is optional.

## Not in this spec
- Publishing a changed model under a new name.
- The name check of a table by PRISM itself.
