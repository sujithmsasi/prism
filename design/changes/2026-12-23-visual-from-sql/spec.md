# Spec: the Visual tab reads the SQL

- Intent: `./intent.md` (draft; reviewed with the pull request)
- Status: draft; reviewed with the pull request
- Decisions: adds D197; relies on D50, D115, D161

## Design
- Spec fields: none.
- Core. `prism/core/sql_view.py` reads one query into blocks (each `WITH` part, each inner query, the result), and each block
  into tables, joins, filters and columns. `change` puts one edit into the same SQL text and leaves the other text alone.
  `prism/core/sql_text.py` finds the place of each piece in the text. After each edit, the new text is parsed and must equal
  the old tree with the same edit.
  `modelling.sql_parts` does this for a model and also tries the SQL on empty inputs.
- The SQL is the only copy of the logic. The Visual tab holds nothing of its own.
- SQL that cannot be read gives a message, and the SQL stays as it is.
- Kept build. When a suggestion, the agent, the start of steps or "Edit this SQL" replaces the build, the earlier model is
  kept. It is saved as `earlier.yaml` beside the draft. "Bring it back" swaps the two.
- A suggestion changes only the build and the key. Tests, parameters and load settings stay.
- API and CLI. `POST /api/domains/{domain}/models/sql-parts` with a spec and one optional edit. The save body and the model
  detail gain `earlier`.
- UI. `SqlVisual.tsx` (Visual tab for SQL and steps), `SqlFlow.tsx` (the diagram). The SQL tab of a mapping shows the SQL
  that PRISM makes from it.
- Engines: no change.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | ui | a SQL model | the person opens Visual and goes back to SQL | the SQL is the same text, and the page has no unsaved change |
| A2 | test, ui | SQL with `WITH` parts, joins, filters, `UNION ALL` and inner queries | Visual opens | each part shows its tables, joins, filters and expressions |
| A3 | ui | a SQL model with several parts | Visual opens | a diagram shows the way from the inputs to the result, and a click on a box shows that part |
| A4 | test, ui | a SQL model in Visual | one expression, filter or join is changed | only that place in the SQL changes, and comments stay |
| A5 | test, ui | an expression that is not complete | it is entered | it is refused with a message, and the SQL does not change |
| A6 | test, ui | an expression with a column that does not exist | it is entered | the page says the SQL does not build yet, and why |
| A7 | test, ui | a SQL model | the person starts again from the inputs, saves and loads the page again | "Your earlier SQL is kept" is shown, and "Bring it back" gives the same SQL |
| A8 | ui | a model with a visual mapping | the SQL tab opens | the SQL made from the mapping is shown, and can be edited after one click |
| A9 | ui | a model in steps | Visual opens | the diagram and the parts are shown, and nothing can be changed there |
| A10 | test, ui | an edit that is on its way | the person saves, clicks again or types in the SQL tab | the save waits for it, a second click cannot land on another line, and the typed SQL stays |

## Tests to write first
- A2, A4 to A7, A10: `tests/test_sql_view.py`
- A1, A3 to A10: `web/src/pages/sqlVisual.test.tsx`

## Standards check
- thin-front-ends: the API and the page call `modelling.sql_parts`. No SQL is read in the browser.
- plain-language: "Starts from", "Same value", "Worked out", "Keep all rows, even with no match".
- decisions-log: D197.
- specs-from-the-ui: no new spec field.

## Risks and rollback
- An edit could change the meaning of other SQL. Each edit changes the text at one place, and the parser compares the
  result with the old query. When they differ, the edit is refused.
- Two edits close together. Each edit carries what the page showed, and is refused when the SQL there is not the same.
- A new name for a column in an inner part is not carried to later parts. The page then says that the SQL does not build yet.
- Rollback: revert the merge. An `earlier.yaml` file that stays behind is not read by older code.

## Not in this spec
- Adding or removing tables and joins in Visual for a SQL model, and turning SQL into typed steps.
