# Intent: choose a skill from a list and see what it gives

- Date: 2026-12-26
- Owner: data engineer
- Status: draft; reviewed with the pull request
- Ticket: none

## Problem
The Build step of a model shows each skill as a card with one line of text. A base table has three skills, and a
mart has one. A card does not say when the skill fits, what tables it needs, or what the agent will make with it.
More skills as cards would fill the page.

## Outcome
A person picks a skill from one list, and the page shows what that skill is for and what the draft will have,
before the agent runs.

## Result checked on one real case
A new base model in `finance_accounting` with the input `settlement_details`. The Build step shows one "Skill"
list with seven skills. Choosing "Stack similar sources" shows when to use it, that it needs two tables, what the
draft will have, and an example to start from. A note says that only one table is chosen.

## Constraints
- plain-language (D142), thin-front-ends, company-free, onboarding-and-models
- D52 (a skill is a markdown file), D166 (a change to a skill needs a live AI test run)
- No new dependency
- The Inputs step of the same page is being changed on another branch, so this change stays inside the Build step

## Not in this intent
- As a data engineer, I can add a skill of my own domain from the page.
- As a requester, my request is built with the skill that fits it, and not always with the first skill of the layer.

## Open questions
- None
