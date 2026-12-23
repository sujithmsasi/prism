# Intent: open the Visual tab on a SQL model and keep the SQL

- Date: 2026-12-23
- Owner: data engineer
- Status: draft; reviewed with the pull request
- Ticket: none

## Problem
An agent writes a model as SQL. When a person opens the Visual tab, the page throws the SQL away and suggests a simple
mapping from the inputs. Going back to the SQL tab then shows an empty box. The person cannot see the SQL as a picture,
and can lose the work by saving.

## Outcome
The Visual tab shows the SQL that is there: a diagram of how the rows flow, and the joins, filters and expressions of
each part. Moving between the tabs changes nothing. When a person does replace the build, the earlier one can be brought back.

## Result checked on one real case
A base model that joins three payment reports, with 187 lines of SQL and seven `WITH` parts. After opening Visual and
coming back, the SQL is the same text. A change to one expression changes one line.

## Constraints
- thin-front-ends, plain-language, company-free, onboarding-and-models
- D161 (sqlglot is pinned)
- No new dependency

## Not in this intent
- As a data engineer, I can add a table or a join to a SQL model from the Visual tab.
- As a data engineer, I can turn a SQL model into typed steps.

## Open questions
- None
