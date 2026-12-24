# Spec: see at once what is wrong in a failed worked example

- Intent: `./intent.md` (draft; reviewed with the pull request)
- Status: draft; reviewed with the pull request
- Decisions: adds D203; changes how D173 shows a failing example

## Design
- Spec fields: none.
- Core. `modelling.run_example` puts each expected row beside one output row. A full match comes first, then equal key
  columns, then the most equal columns. When the example tests the whole key, only a row with that key belongs to it. An output row is used once, so two expected rows never point to the same one. An expected row with no
  equal column anywhere is missing, unless one expected and one output row are all that is left. With "exactly these rows",
  output rows that are left are extra. `compare` holds the wrong, missing and extra rows, and `tested_columns` the columns
  the example tests. The message counts them, and names the first missing row and the first wrong values.
- API and CLI: no new route. The results have the new field.
- UI. `web/src/components/ExampleDiff.tsx` shows the rows on the model page and in a request. Only the tested columns show.
  With more than 8, the wrong ones come first, and 8 show. "Show all columns" opens the full rows. The raw text is gone from
  the model page for these examples.
- Engines: no change. Worked examples run on the local engine.
- Results saved before this still show, as they have the same shape.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | ui, test | an example that tests 2 columns of a wide table, with one wrong value | Verify opens | only the 2 columns show, and the wrong value is marked |
| A2 | ui, test | an expected row that no output row is like | Verify opens | the row says it is missing |
| A3 | ui, test | "exactly these rows", and the model gives more | Verify opens | each row too many says it is extra |
| A4 | test | rows too many, and the example does not ask for exactly these rows | the example runs | they are not named, and it passes when the expected rows are there |
| A5 | ui, test | the table of A1 | "Show all columns" is pressed | the other columns show too, and one more press hides them |
| A6 | test | an example that tests more than 8 columns | Verify opens | 8 show, the wrong ones first |
| A7 | test | the same example in a request | its Verify stage opens | the same table shows |

## Tests to write first
- A1 to A4: `tests/test_request_example_scope.py`
- A1 to A3, A5, A6: `web/src/components/exampleDiff.test.tsx`
- A7: `web/src/pages/requests.test.tsx`

## Standards check
- thin-front-ends: core pairs the rows and finds the wrong columns. The page only shows them.
- plain-language: "Missing row", "Extra row", "Model gave".
- decisions-log: D203.

## Risks and rollback
- The message of a failed example has new words. Fix with agent and Send back pass it to the agent, so it names the wrong
  values and the missing row.
- Rollback: revert the merge. No stored data changes.

## Not in this spec
- The rows under a failed rule.
