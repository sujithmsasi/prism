# Intent: take a request from an accepted spec to a published model

- Date: 2026-12-10
- Owner: originator of a model request; reviewer who approves it
- Status: approved 2026-12-10
- Ticket: none

## Problem
After the spec is accepted, a request stops at Plan: the button does nothing and the model has to be built by hand
on the Models page, with no record linking it back to the spec, no evidence that it meets the acceptance lines and
no review before it is published. Flags are also unclear: what they mean, and what answering "ok" does.

## Outcome
Accepting the spec leads, stage by stage, to a published model: the agent drafts the plan and its checks, builds
the model, verifies every acceptance line, and reviews it; people correct, confirm what a machine cannot see and
decide flags; someone who did not write it approves; the evidence sits beside the approve button.

## Result checked on one real case
Mock Jira FIN-102 request, rule-based agent: plan.md maps A1 to `key_unique`; the build drafts a new model; Verify
passes A1, waits for a person on the masking line; review flags the card-like output column; the originator cannot
approve, the data steward can; the model is published v1.

## Constraints
- D105 delivery loop: each stage ends in a reviewed file; NOT OBSERVED is never a pass.
- D52 modelling agent and D129 model publish are reused, not copied.
- Checks run on the output only and cannot read files.

## Not in this intent
- As a reviewer, I can check a line against the inputs or another system automatically.
- As a domain owner, I see turnaround per stage across all requests.

## Open questions
- OQ1 Should approval be limited to the steward role once roles are enforced? -> domain owner (role)
