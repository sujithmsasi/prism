# Spec: the agent's review is done once, and simple fixes are made at once

- Intent: `./intent.md` (approved 2026-12-20)
- Status: approved 2026-12-20
- Decisions: D168

## Design
- `request_delivery.review_findings(..., before, decided)`: with `before` (the model YAML last reviewed) it diffs
  the YAML. No change: no AI call. A change: the prompt gets the diff and the decided points, and AI points are
  kept only when they name an identifier on a changed line. Rule and key-check findings carry a `fix`.
- `request_delivery.apply_fix`: `rule_stops_run` sets a business rule to active; `key_checks` adds the generated
  key tests. The model is saved; no agent call.
- `change_requests._build_turn`: one retry when an asked change is not made; then the build review, whose points
  become Build flags (`build_review`, `review_base`).
- `_review_turn`: reuses the Build review when the YAML is unchanged; Build decisions carry over with `decided_in`.
- `_use` / `use_suggestion`: direct fixes made now at Build, Verify and Review (Verify reruns there); other
  suggestions queued. API: `POST .../flags/{id}/use`, `POST .../flags/use-all`.
- `_accept_block` at Review: refused while Verify lines fail after the last change.
- Web: Build's flag card is "The agent's review of the build"; "Make this change now" on a setting fix;
  "Use all suggestions" when two or more open flags have one; "(decided in Build)" on carried decisions.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | a build with a warn-only check | the build is made | Build has the agent's flags; Mark build ready waits for them |
| A2 | test (python) | a "make this check stop the run" flag | Use this suggestion | the rule is active in the model, no rebuild ran |
| A3 | test (python) | a setting flag and a SQL flag | Use all suggestions | the setting is made, the SQL point is queued |
| A4 | test (python) | Build flags decided, model unchanged | send to Review | Review shows them decided in Build; no AI call |
| A5 | test (python) | a rebuild changed one line | Review | only points naming changed names are new |
| A6 | test (python) | the agent's build left an asked change not made | build | the agent tried once more, and only once |
| A7 | test (python) | Review with a queued setting change | send back | PRISM makes it, Verify runs again, the request stays in Review |
| A8 | test (web) | Build with a setting flag and another flag | open the page | "Make this change now" and "Use all suggestions" call the new endpoints |
| A9 | test (web) | Review with a point decided in Build | open the page | it says "decided in Build" |
| A10 | test (python) | the reviewer asks a change on a point kept in Build | rebuild, then Review | the point is open in Build and in Review |
| A11 | test (python) | the agent's retry does not build | send back with a note | the first build stays on disk and is shown |
| A12 | test (python) | a setting change PRISM cannot make | Use this suggestion | the flag stays open and says why; a second use queues it |
| A13 | test (python) | Review with a failing Verify line | approve | refused with "After the last change, lines fail" |
| A14 | test (web) | a setting change PRISM could not make | open the page | the flag says so and offers the suggestion again |
