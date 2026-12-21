# Spec: a request's type sets its steps

- Intent: `./intent.md` (approved 2026-12-20)
- Status: approved 2026-12-20
- Decisions: D170

## Design
- `access.REQUEST_TYPES` and `request_types(settings)`: the four types with their steps; Emergency has
  `review_within_days`. `set_request_type` saves wording, on or off and days in settings.local.yaml.
- `change_requests`: `req["type"]` set at create; `_steps`, `_next_stage` skip what the type leaves out;
  `submit_intent` sends a Minor fix or Emergency straight to Build with the named engineer; `accept` at Build runs
  `_beyond_minor` (logic, key, inputs, listed columns) and `_move_up` to Change and Intent review; verify to live for
  Emergency sets `late_review` with a due date; `late_review()` by a lead (role mode) who did not build it;
  `reopen_spec` moves a light type up. `get_request` marks skipped stages; the list carries type and late review.
- API: `type` on create, `POST .../late-review`, `PUT /api/access/request-types/{key}`.
- Web: Type select on Start request; the type badge; skipped steps struck through; Send to the engineer at Capture;
  the late review box on a live Emergency; request types on Settings > Access.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | a request | raise with or without a model | Change for a model, New asset without; Change, Minor fix or Emergency without a model refused |
| A2 | test (python) | Minor fix | submit naming the engineer | Build, with intent, spec and plan skipped; Mark build ready goes to Verify |
| A3 | test (python) | Minor fix whose SQL changed | Mark build ready | moved up to Change, back at Intent review, reason on the timeline |
| A4 | test (python) | Minor fix | ask to change the spec | moved up to Change |
| A5 | test (python) | Emergency | accept Verify | live, late review due; the builder cannot review it; another person can, once |
| A6 | test (python) | role mode Emergency raised by a product owner | a steward, then the data engineering lead, review it later | the steward is refused; the lead's review is recorded |
| A7 | test (python) | Access | edit Emergency days, switch Minor fix off | saved; New asset cannot be switched off; a Minor fix is refused while off |
| A8 | test (python) | API | create with a type, late review, edit a type | the type is kept; the routes answer |
| A9 | test (web) | Settings > Access | edit Emergency days | the new days are sent |
| A10 | test (web) | a live Emergency | open | the review box shows; Mark it as reviewed posts the note; skipped steps are marked |
| A11 | test (python) | a Minor fix or Emergency at Capture | open | the next person is the engineer at Build; an Emergency carries its review days |
| A12 | test (python) | a request made before types | open | no step is skipped |
| A13 | test (web) | an Emergency at Verify | open | the button reads Make it live and says a lead reviews it within the days set |
| A14 | test (web) | Start request on a model, Minor fix switched off | open the Type list, pick Emergency | only Change and Emergency show, with what each is for; the request is raised as Emergency |
| A15 | test (web) | a Minor fix at Capture | open | the button reads Send to the engineer |
