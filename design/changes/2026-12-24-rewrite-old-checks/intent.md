# Intent: the agent rewrites old checks for the new columns

- Date: 2026-12-24
- Owner: data engineer
- Status: draft; reviewed with the pull request
- Ticket: none

## Problem
When a request changes the columns of a model, some checks use columns that are gone (D201). A person can remove them, or
write them again by hand. Removing them loses what they checked. Writing them by hand needs a person who knows both the old
and the new columns.

## Outcome
In the Verify step, one button asks the agent to rewrite these checks for the columns the table has now. The person sees each
check before and after, what PRISM found out about the new one, and picks the ones to use. Undo brings the old ones back.

## Result checked on one real case
A base model where a request replaced summary columns with source columns. Eleven rules and some worked examples use columns
that are gone. The agent answers for each one: a new check, or a reason why it can only be removed.

## Constraints
- thin-front-ends, plain-language, company-free, onboarding-and-models
- D145 (names are checked against the real columns), D153 (how sure the AI is), D154 (masked values), D162 (who wrote an example)
- No new dependency

## Not in this intent
- As a data engineer, I can ask the agent to change a check that runs and fails. Such a check can be right about the table.
- As a data engineer, I can do the same inside a request, with Fix with agent.

## Open questions
- None
