# Spec: the right person builds a request and a different person reviews it

- Intent: `./intent.md` (approved 2026-12-20)
- Status: approved 2026-12-20
- Decisions: D167

## Design
- `change_requests.builders(req)`: named engineer, person authors of plan.md and build.md, acceptors of plan,
  build and test-record. `authors(req)` = starter + builders; intent and spec edits no longer count.
- `_cannot_take`: Plan, Build and Verify refuse the spec's acceptor or the person named to accept it; Review
  refuses authors with "wrote" or "built" in the message. `accept` refuses naming yourself as engineer.
- `needs_engineer(req)`: engineer stage, no engineer, and the request names people at its hand-offs.
  `_not_assignee` then refuses every signed-in actor with `NO_ENGINEER`; `get_request` returns `needs_engineer`.
- `send_back` from Review with no engineer: `_engineer_back` names the starter, else who accepted Verify or Build,
  never the reviewer.
- `request_delivery.change_scope(spec)`: the SQL a change check reads (every step of a multi-step model) and the
  names it skips (inputs, aliases, the model, its steps).
- Web: the "Who this stage is with" bar says no engineer is named yet; "Review is locked" says started or built.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | the steward corrected intent.md | the engineer sends to review | the steward is in the reviewer list and can review |
| A2 | test (python) | the admin accepted Plan, Build and Verify | send to review | the admin is not in the list; naming the admin is refused with "built this request" |
| A3 | test (python) | the steward is named on the spec | accept the spec | the steward is not offered as engineer; naming themselves is refused |
| A4 | test (python) | a request in Plan with names but no engineer | steward or engineer acts | refused with "No engineer is named"; after naming the engineer, they can act |
| A5 | test (python) | Review on a request with no engineer | steward sends it back | Build is with the engineer who started it; the steward cannot act |
| A6 | test (python) | a multi-step model and asked changes naming the model and a step | change check | made changes stay made; a missing column is still Not made |
| A7 | test (web) | Build with no engineer named | open the page | the bar says no engineer is named yet, offers Name a person, no next step |
