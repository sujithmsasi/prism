---
name: spec
title: Spec for a model request
description: How the accepted intent will be built and checked. The request agent drafts it from the intent and the standards; a reviewer accepts it.
---
# Spec: <outcome in a few words>

- Intent: intent.md (accepted <YYYY-MM-DD>)
- Status: draft
- Layer: <base, master or mart>
- Model: <snake_case model name>

## Design
<Inputs, grain and key, how the model is built, and what it outputs.>

## Acceptance
Each line is one observable check: given a state, when an action, then a result.

| # | Given | When | Then |
|---|---|---|---|
| A1 | <state> | <action> | <result> |

## Standards applied
- <skill or standard, and how this design follows it>

## Risks and rollback
<What could break and how to undo it.>

## Not in this spec
- <deferred items>
