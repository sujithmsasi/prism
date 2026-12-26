# Intent: a repeated column name shows in Build, on its row

- Date: 2026-12-26
- Owner: data engineer who builds a model with many columns
- Status: approved 2026-12-26

## Problem
A model with 65 target columns had the same name on two of them. Build said nothing.
Verify said "target column names must be unique", with no name and no place.
Back in Build, the two columns had to be found by reading 65 rows.

## Outcome
While a person works in Build, the page says which columns have the same name, and takes them to each row.

## Result checked on one real case
A draft base model with 65 target columns from three inputs. Column 40 gets the name of column 3.
Build marks rows 3 and 40 in red, with the number of the other row, and a button goes from one to the next.

## Constraints
- D10: the rule stays in core. The page shows core's answer and has no copy of the rule.
- plain-language (D142), thin-front-ends.
- Other work changes the Inputs step and the "Ask the agent" tab of the same page, so this stays out of both.

## Not in this intent
- As a data engineer, I can search the target columns of a model by name.
- As a data engineer, I see a repeated column name in a step of a multi-step model while I type it.

## Open questions
- None
