# Intent: see at once what is wrong in a failed worked example

- Date: 2026-12-24
- Owner: data engineer
- Status: draft; reviewed with the pull request
- Ticket: none

## Problem
On the model page, a failed worked example shows raw rows as text. An expected row has only the columns the example
tests. An actual row has every column of the table. The two cannot be compared by eye, and nothing marks the wrong value.

## Outcome
Expected and actual stand one below the other, with only the tested columns. The wrong value is marked. A row that is
missing or extra says so. One click shows all columns.

## Result checked on one real case
An example that tests two columns of a wide table. It expects two rows and gets three. The page shows two columns, one
wrong value, one missing row and two extra rows.

## Constraints
- thin-front-ends, plain-language, company-free
- D173 (a failing example says what differs)
- No new dependency

## Not in this intent
- The rows under a failed rule. They still show every column.

## Open questions
- None
