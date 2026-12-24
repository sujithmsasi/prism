# Spec: checks that no longer fit the table

- Intent: `./intent.md` (draft; reviewed with the pull request)
- Status: draft; reviewed with the pull request
- Decisions: adds D201; relies on D136, D145

## Design
- Spec fields: none.
- Core. `grounding.missing_columns` gives the columns a rule uses that the output does not have. When a rule cannot run for
  that reason, its result carries `missing_columns` and a plain message. Worked examples already carry `missing_columns`.
- A rebuild by a request keeps the older checks, as before. The build's note now names those that use columns the new build
  does not have. When the earlier SQL was kept, nothing is said.
- API and CLI: no new route. The test results of a preview gain `missing_columns` on rules.
- UI. In the Verify step of a model, a box lists these checks with the columns they need, and removes them in one click.
  Undo stays until the draft is saved. Each rule or worked example that does not pass also has its own remove button.
- Engines: the tests of a model run the same way on both engines, so a rule on Spark gives the same message.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test, ui | rules that use columns the table does not have | the tests run | each result names the missing columns in plain words |
| A2 | test, ui | rules and worked examples of that kind | Verify opens | a box lists them together, with the columns each one needs |
| A3 | test, ui | that box | the person presses the remove button | the checks go, the tests run again, and the box is gone |
| A4 | test, ui | checks that were just removed | the person presses Undo | the checks are back, and other changes stay |
| A5 | test, ui | checks that were just removed | the draft is saved | the saved draft does not have them |
| A6 | test, ui | a rule or a worked example that does not pass | the person presses its own remove button | only that check goes |
| A7 | test | a model with older checks | a request rebuilds it without their columns | the checks stay, and the build's note names them |
| A8 | test | a rule that fails for another reason, or one with a query or a name in double quotes | the tests run | it is not listed as out of date |

## Tests to write first
- A1, A8: `tests/test_modelling.py`
- A7: `tests/test_request_fixes.py`
- A2 to A6: `web/src/pages/outdatedChecks.test.tsx`

## Standards check
- thin-front-ends: core decides which columns are missing. The page only takes checks off the draft.
- plain-language: "checks use columns that this table does not have".
- decisions-log: D201.
- specs-from-the-ui: no new spec field.

## Risks and rollback
- A column can be missing by mistake, and then the check is right. So nothing is removed without a click, and the box says to
  keep the checks when the columns are still needed.
- Rollback: revert the merge. No stored data changes.

## Not in this spec
- The agent rewriting old checks for the new columns.
