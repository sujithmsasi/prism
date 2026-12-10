# Spec: model list actions, mart layer, side-bar tooltips, agent-first new model

- Intent: `./intent.md` (approved 2026-12-10)
- Status: approved 2026-12-10
- Decisions: D128 (relies on D50, D76, D94, D100, D115)

## Design
- Spec fields: `layer` on a model spec takes `base`, `master` or `mart`; tables land in `<layer>.<model>`.
- Core:
  - `modelling.delete_model(settings, domain, model, actor)`: removes the model's local folder (draft, published,
    runs); a repo model is hidden in this workspace through `local_overrides.hide_model` (`hidden_models`); refused
    with `ModelError` when `model_users` finds a model input or a workflow node or wait that names it; records
    `model_deleted` in the activity log. The output table is kept.
  - `modelling.model_names` and `load_model` skip hidden repo models; `modelling.layer_counts` reads only each
    spec's layer; `navigation.sidebar` returns `models: {base, master, mart, total}`.
  - `model_skills/star_schema.md` (layers: mart). `legacy_import` accepts `mart`.
- API: `DELETE /api/domains/{domain}/models/{model}` (404 unknown, 409 still used).
- UI:
  - `components/ui/tooltip.tsx`: portal tooltip, hover after 350 ms, focus at once, Escape and scroll close it,
    linked by aria-describedby, works on disabled items.
  - `AppShell.tsx`: `NavItem` `tip`; `NAV_TIPS` for every item; "Models" with a total; Base, Master, Mart and Import
    existing job under it while a Models page is open, with counts.
  - `router.ts`: `models` route takes `?layer=`; `model` route takes `?layer=&prompt=` for a new model.
  - `ModelsPage.tsx`: Describe what you need box (Enter opens a new model with the words); layer tabs with counts,
    status filter and search; row checkboxes, select all, a selection bar (Run, Delete, Clear); confirm panel naming
    repo models; per-model results; a row menu (Open, Run now, Duplicate, Query output, Delete).
  - `ModelDesigner.tsx`: a new model starts on the given layer with the words as the agent prompt, on the Ask the
    agent tab, first in the tab list; Visual, SQL and Steps follow under "Review as"; a note shows the words until
    Build. Layer selects offer mart; Query data lists mart tables.
- Engines: unchanged (both create the layer's namespace on write).

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (py) | a mart model on synthetic inputs | save and run | it writes `mart.<model>`; star_schema is a mart skill |
| A2 | test (py) | a UI model with a draft, published copy and a run | delete | the folder is gone, it is not listed, a second delete is 404-equivalent, activity has `model_deleted` |
| A3 | test (py) | a repo model | delete | hidden in this workspace; repo file unchanged; not loadable |
| A4 | test (py) | a model read by another model, and one run by a workflow | delete | refused, readers named |
| A5 | test (py) | the API | DELETE | 200, then 404; 409 for a model a workflow runs |
| A6 | test (web) | the shell on a Models page | render | every side-bar item has a tooltip; Base, Master, Mart and Import with counts |
| A7 | test (web) | a tooltip | focus, blur, hover, Escape | shows at once, hides, shows after the delay, closes |
| A8 | test (web) | four models | filter by layer and search | only matching rows |
| A9 | test (web) | the list | type in Describe what you need, press Enter | a new model route with layer and prompt |
| A10 | test (web) | two selected, one refused by the server | confirm delete | per-model results, refusal shown |
| A11 | test (web) | a row menu | Run now | the run's message shows |
| A12 | test (web) | a new model | reach Build | Ask the agent is selected |
| A13 | ui | the running app | hover side-bar items, open Models layers, Describe, select and delete | as above, no console errors |

## Tests to write first
- A1-A5: `tests/test_modelling.py`; A6-A11: `web/src/pages/modelsList.test.tsx`; A12: `web/src/pages/models.test.tsx`.

## Standards check
- thin-front-ends: delete, refusals and counts in core. tests-and-verify: every line has a test. decisions-log: D128.
  company-free: synthetic names only. onboarding-and-models and data-standards skills updated for mart.

## Risks and rollback
- The side bar now reads model specs on every page: only the `layer` key, a few files per domain. Rollback: revert
  the branch; hidden repo models come back with Reset local data.
