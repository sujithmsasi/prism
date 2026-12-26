# Intent: a model with joins and totals is built on the Visual tab alone

- Date: 2026-12-26
- Owner: data engineer in a domain team
- Status: approved 2026-12-26
- Ticket: none

## Problem
A model with three inputs, joins, a filter and worked-out columns can be built on the Visual tab (D221). Six things still
send the person to the Steps tab or to SQL, or make the work slow:

1. Totals for each group cannot be made. Typing `SUM()` in a column gives a raw error of the engine.
2. The suggestion maps every column. Taking the unwanted ones out is one click for each column.
3. A join can only say column = column. A fixed value or a range cannot be part of a join.
4. The flow picture does not show the columns of a join, cuts long names, and its boxes cannot be moved.
5. A worked-out column is typed in a box of one line.
6. Small things: a long name is cut in the middle to make the short name, the "no match" note counts rows that the
   filter takes out, the Steps tab starts with a step of empty SQL, and a new short name is not carried into a model
   written in SQL or in steps.

## Outcome
A data engineer builds a model with joins, a filter, worked-out columns and totals for each group on the Visual tab,
without writing a query and without the Steps tab.

## Result checked on one real case
The APS sample database and the synthetic settlement file `settlement_detail_report_batch_9001.csv`. On the Visual tab:
inputs `onetimetransaction`, `paninfo` and `adyen_settlement_detail`; the suggested joins; the filter
`transaction_type = 'sale'`; the columns `merchant_account` and `card_scheme` ticked in the list; three totals (rows,
gross amount, fees). Verify shows 9 rows, one for each merchant and card scheme, the same rows as the Aggregate step
gives today.

## Constraints
- onboarding-and-models (D50, D94, D132): the mapping stays one part of the model spec and compiles to one SELECT.
- engines-and-providers: the SQL is plain, so the local engine and Spark run the same text.
- specs-from-the-ui: every new field is set from the form. No YAML by hand.
- plain-language (D142): every new word on the page.
- No new dependency. The flow picture stays drawn by PRISM's own code.

## Not in this intent
- As a data engineer, I can filter on a total (keep only groups over a value) on the Visual tab.
- As a data engineer, I can add or remove tables on the Visual tab of a model written in SQL.
- As a data engineer, I can save where I moved the boxes of the flow picture.

## Open questions
- OQ1 Does the model runner of LUMEN refuse a model spec with the new mapping fields (`total`, `op`, `value`)? It runs
  the compiled SQL, which is plain. -> LUMEN team, asked in the shared PRISM-LUMEN document.
