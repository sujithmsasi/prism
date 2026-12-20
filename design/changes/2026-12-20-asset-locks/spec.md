# Spec: only the person who holds an asset's lock changes it

- Intent: `./intent.md` (approved 2026-12-20)
- Status: approved 2026-12-20
- Decisions: D171

## Design
- `prism/core/asset_locks.py`: locks in `warehouse/_prism/locks.json` with a history per asset. `guard(kind,
  domain, name, published)` runs in every save, approve, publish, discard, rename and delete of `lifecycle`,
  `catalog`, `modelling`, `run_groups` and `workflows`. It checks only calls marked by the API (`web_call`, set
  in the API middleware) and only in role mode. In a request's scope (`for_request`) the request takes or uses its
  own lock. `done` lets a lock no request holds go after publish, discard or delete.
- `change_requests`: `_lock_model` takes the model's lock for the engineer when the request reaches Plan (Build
  for a light type); every request action runs in the request's scope and afterwards moves the lock to a new
  engineer, or lets it go when the request is live or deleted. A roll back request saves under its own id.
- `open_for_change` (area lead, not models), `hand_over` (owner or admin, not a request's lock), `release`
  (owner of a lock no request holds, or an admin with a reason), `status` / `page` for the asset page.
- API: middleware marks every call; `LockError` answers 409 from any route; `GET /api/domains/{d}/locks`,
  `GET .../locks/{kind}/{name}`, `POST .../open`, `.../hand-over`, `.../release`.
- Web: `AssetLock` card on the model, object, run group and workflow pages; the Access page lists the lock rules.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | PRISM sign-in users (no roles) | a steward saves a published model | saved; nothing locked |
| A2 | test (python) | roles on | an engineer saves a published model; a steward creates a model; an engineer creates one | refused (read-only); refused (role); saved and locked to the engineer |
| A3 | test (python) | a new model locked to an engineer | another engineer saves or discards it; the owner publishes | refused; lock gone and the model now read-only; history shows locked and released |
| A4 | test (python) | roles on | a change comes through the API with nobody signed in | refused: sign in first |
| A5 | test (python) | a Minor fix with an engineer named | submit | the model is locked to the engineer for the request; others refused, the engineer may edit; reassigning moves the lock; deleting the request frees it |
| A6 | test (python) | a model locked as a new asset | a request on it reaches Build | refused, naming the holder |
| A7 | test (python) | a published ingestion object | an engineer edits; an engineer opens it; the lead opens it for a steward; the lead opens a model; the lead opens it for an engineer | refused; refused; refused; refused; opened. The engineer edits, approves and publishes, others are refused, the lock goes |
| A8 | test (python) | a new model | a steward hands it over; the owner hands it over; the old owner releases; an admin releases without, then with, a reason | refused; moved; refused; refused; released with the note |
| A9 | test (python) | a published workflow | an engineer saves; the lead opens it; the engineer saves and discards | refused; saved; the lock goes |
| A10 | test (python) | API, roles on | read the lock, save a published model, the lead opens an object, list locks, an unknown kind | can_edit false with why; 409; opened; listed; 404 |
| A11 | test (web) | the lock card | locks off; published model; locked by a request; lead opens; admin releases | nothing shown; read-only with Ask for a change; owner, request link and history; the open is sent with engineer and reason; release needs a reason |
| A12 | test (python) | an Emergency made live | it goes live | the request's lock goes, with the reason on the history |
| A13 | test (python) | a Minor fix with an engineer named | the engineer or the lead publishes or deletes the model outside the request | refused |
| A14 | test (python) | a live request rolled back by the product owner | the product owner edits or discards the model | refused: the roll back's lock has no owner until an engineer is named |
| A15 | test (python) | roles on | an engineer, then a data scientist, creates a mart model | refused; saved and locked to the data scientist |
| A16 | test (python) | a save that fails its checks | save | nothing is locked |
| A17 | test (python) | a Minor fix at Build | a steward asks the agent for the missing file | refused |
| A18 | test (python) | the build fails while a Minor fix is sent to the engineer | submit | the request stays at Capture and holds no lock |
| A19 | test (python) | roles on | a steward, then an engineer, creates a run group; another engineer, then the lead, publishes; the engineer deletes it | refused; locked; refused; published and unlocked; refused (published) |
| A20 | test (python) | a locked asset | it is renamed | the lock and the history move with it |
| A21 | test (web) | the lock card | an unpublished asset the viewer may not make; the owner hands over | "You cannot change it"; the hand-over is sent to the other engineer |
