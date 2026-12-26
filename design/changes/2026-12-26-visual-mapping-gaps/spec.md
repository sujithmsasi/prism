# Spec: a model with joins and totals is built on the Visual tab alone

- Intent: `./intent.md` (approved 2026-12-26)
- Status: approved 2026-12-26 (each part is reviewed with its pull request)
- Decisions: D223 to D228; relies on D50, D51, D115, D197, D221

## Design

### Part 1. Totals for each group (D223)
- Spec fields: a target column of a mapping can have `total`: `sum`, `count`, `count_distinct`, `min`, `max`, `avg` or
  `own` (the expression already holds its total). Left out, the column is a plain value, so every older spec loads and
  is written as before.
- Core: `model_spec.compile_mapping` wraps a total column in its function and adds `GROUP BY` with the expressions of
  the other columns. A fixed value (a number or a text in quotes) is left out of the `GROUP BY`. A key column cannot be
  a total. `model_spec.mapping_problem` names a column that holds `SUM()` or another total with no `total` set, in plain
  words, before the engine sees it.
- UI: a "Total" choice on each target column, a note that says what one row of the model is, and a button that makes
  the grouped columns the key. `modelEdit.compileMapping` gives the same text as core.
- Engines: the compiled SQL is plain `GROUP BY`, the same for the local engine and Spark.

### Part 2. Tick list to choose columns (D224)
- Spec fields: none.
- UI: "Choose columns" above the target columns: each input with its columns and a tick box, "All" and "None" for an
  input, and a search box. A tick adds the column as `short_name.column`; taking the tick away removes it, also from the
  key. A worked-out column is not touched.

### Part 3. A join with a fixed value or a range (D225)
- Spec fields: a join pair of a mapping can have `op` (`=`, `<>`, `<`, `<=`, `>`, `>=`; left out means `=`) and, in
  place of `left`, a `value` (a number, a text in quotes, a date, true or false).
- Core: `compile_mapping`, the join notes of Verify and the cross checks read both. A new primary input turns the
  sign round (`<` becomes `>`), and a fixed value of a turned join becomes a filter.
- UI: a choice of sign between the two columns, and "a fixed value" in the left list.

### Part 4. The flow picture (D226)
- UI: `SqlFlow` boxes are as wide as their longest name needs, up to a limit, and the full name shows on hover. A box
  of a joined table says its join columns. A box can be moved; the lines follow. In a visual mapping, a line drawn from
  one input to another adds the join. Places of boxes are not saved.

### Part 5. A large box for a worked-out column (D227)
- UI: a button on each target column opens a large box with the expression, the columns of each input to put in with
  a click, and ready patterns (if and else, first value that is not blank, round, join text).

### Part 6. Small fixes (D228)
- Core and UI: a name of one word is its own short name, never cut. The "no match" note counts the rows that pass the
  filters of the mapping. The Steps tab of a model with no build starts with the choice of a step, not with a step of
  SQL. `modelling.rename_input` carries a new short name into the SQL of a model and into its steps.

## Acceptance

| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | a mapping with `merchant_account` and a column with `total: sum` | it compiles | the SQL has `SUM(...)` and `GROUP BY` of the other columns |
| A2 | test | a mapping grouped by `currency_code` on the seeded inputs (each sample row has its own merchant) | Verify | one row for each currency, and the totals add up to the total of all rows |
| A3 | test | a column with `SUM(x)` and no total | Verify | a plain message names the column and says to choose a total |
| A4 | ui | the demo model | "Sum" is chosen for a column | the note says what one row is, and the key button sets the key |
| A5 | ui | a mapping with 38 suggested columns | "None" then two ticks | two target columns stay |
| A6 | test | a join with `value` and one with `op: ">="` | it compiles and runs | the `ON` holds both conditions, and the rows are right |
| A7 | ui | a join | "a fixed value" is chosen and a value typed | the join shows the value, and Verify passes |
| A8 | ui | the demo model | the Visual tab opens | each joined box names its join columns, and no name is cut |
| A9 | ui | two inputs with no join | a line is drawn from one to the other | the join is added on the columns with the same name |
| A10 | ui | a target column | the large box opens, a column and a pattern are clicked | the expression holds both |
| A11 | test | a filter that takes out rows without a match | Verify | the "no match" note does not count them |
| A12 | test | a model written in SQL, and one in steps | an input gets another short name | the SQL and the steps read the new name |
| A13 | ui | a new model with inputs | the Steps tab opens | the choice of a step shows, and no step of SQL |

## Tests to write first
- Part 1: `tests/test_visual_totals.py`, `web/src/pages/visualTotals.test.tsx`
- Part 2: `web/src/pages/columnTicks.test.tsx`
- Part 3: `tests/test_join_conditions.py`, `web/src/pages/joinConditions.test.tsx`
- Part 4: `web/src/components/sqlFlow.test.tsx`
- Part 5: `web/src/pages/formulaBox.test.tsx`
- Part 6: `tests/test_visual_small_fixes.py`, `web/src/pages/visualSmallFixes.test.tsx`

## Standards check
- onboarding-and-models: the mapping is still one build of the model spec. Nothing moves into onboarding.
- thin-front-ends: what the SQL is, and what is wrong with it, is decided in core. The page edits the draft and shows
  the same text.
- specs-from-the-ui: `total`, `op` and `value` are set in the form.
- engines-and-providers: plain SQL only. The spec is the same for both engines.
- plain-language: the new labels, notes and messages pass the scanner.
- decisions-log: D223 to D228, one for each part.
- company-free: synthetic data and seeded names only.

## Risks and rollback
An older spec has none of the new fields, so it loads, compiles and is written as before. A model that uses them
compiles to plain SQL. The model runner of LUMEN runs that SQL; whether it also accepts the new fields in the spec file
is asked (OQ1). To undo, change the column back to no total, or the join pair back to a column.

## Not in this spec
A filter on a total, new tables on the Visual tab of a model written in SQL, saved places of the flow boxes.
