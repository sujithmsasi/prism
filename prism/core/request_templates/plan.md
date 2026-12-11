---
name: plan
title: Plan for a model request
description: How the accepted spec will be built and how each acceptance line will be checked. The request agent drafts it; a reviewer accepts it.
---
# Plan: <outcome in a few words>

- Spec: spec.md (accepted <YYYY-MM-DD>)
- Status: draft
- Model: <snake_case model name> (<layer>)

## Steps
1. <what the agent builds or changes, in order>

## Checks
How each acceptance line is checked in Verify. How is test (a model test), sql (a query on the output that returns
the rows breaking the line; none returned means it holds) or person (someone looks and confirms).

| # | Acceptance | How | Check |
|---|---|---|---|
| A1 | <the line> | test | `key_unique` |

## Risks
- <what could go wrong in the build and how the checks catch it>
