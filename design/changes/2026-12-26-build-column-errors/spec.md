# Spec: a repeated column name shows in Build, on its row

- Intent: `./intent.md` (approved 2026-12-26)
- Status: draft; reviewed with the pull request
- Decisions: adds D221; builds on D10 and D50

## Design
- Spec fields: none. A spec that loaded before loads now.
- Core:
  - `model_spec.repeated_names` gives each repeated name with its places. `Mapping` uses it, and the message names
    the columns and their numbers. Before, `ModelSpec._cross_checks` said only that names must be unique.
  - `modelling.check` validates a model and builds nothing. Errors come back by field path. A repeated name gives
    one error for each row, with the path `build.mapping.columns.<row>.name`, also when another column has a wrong name.
- API: `POST /api/domains/{domain}/models/check`, the same body as preview.
- UI (`ModelCheck.tsx`, `ModelDesigner.tsx`):
  - Build asks for the check a moment after the last change, for a model that has a build.
  - The target columns table has row numbers. A row with a fault is red and has the message under the name.
  - The head of the table says how many columns need another name, with "Show the next one".
  - A list under the tabs has every fault, in any tab. "Show" opens the Visual tab on that row.
  - A button beside the tabs goes to the first fault. The failed Verify has "Show in Build", which does the same.
- Engines: no change.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | ui, test | a mapping model open in Build | a column gets the name of another column | both rows are red, each with the number of the other, and no trip to Verify is needed |
| A2 | ui, test | a model with 65 columns and two repeated names | "Show the next one" is pressed again and again | each of the four rows comes into view in turn, with the cursor in its name |
| A3 | ui, test | the faults of A1, and the SQL tab open | "Show" is pressed on a line of the list | the Visual tab opens on that row |
| A4 | ui, test | the same model in Verify | the page shows | the message names the repeated names and their column numbers, and "Show in Build" goes to the first row |
| A5 | ui, test | the faults of A1 | the name is corrected | the red marks and the list go away |
| A6 | test | a column with a wrong name and two with the same name | the check runs | all three rows are named |
| A7 | test | a good model | the check runs | it passes, and nothing is built |
| A8 | ui, test | a key column that is not a target column | Build shows | the list says so |

## Tests to write first
- A1, A4, A6, A7, A8: `tests/test_model_check.py`
- A1 to A5, A8: `web/src/pages/modelCheck.test.tsx`

## Standards check
- thin-front-ends (D10): core finds the rows. The page reads the paths in the answer.
- plain-language: "Column 40 has the same name. Give each column its own name."
- decisions-log: D221.

## Risks and rollback
- One small call after each pause in typing. It validates only, and an answer is kept for a minute.
- The message for a repeated name now has the path `build.mapping.columns`, not `spec`. Nothing reads the old text.
- To undo: revert the pull request.

## Not in this spec
- A search box for target columns.
- Repeated names in the columns of a step, or in SQL.
