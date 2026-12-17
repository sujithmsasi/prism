# Intent: show how sure the AI is, and what to check before accepting

- Date: 2026-12-17
- Owner: product owner for PRISM
- Status: approved 2026-12-17
- Ticket: none

## Problem
AI suggestions in PRISM (an AI object draft, an assistant spec proposal, a Fix with agent option) look equally
sure whether they rest on firm evidence or on a guess. A draft that validates can still pick a key that is unique
only in 15 sample rows, a business rule true only for the sample, or leave a personal column unmarked. Accepting is
one click, so nothing makes a person look at the few things that cost the most when wrong.

## Outcome
Every AI suggestion carries a level (high, medium or low) with short reasons in plain words; low says a person
must look closely. Before accepting, the person ticks a short list (key columns, load pattern, personal or card
columns, rules still to confirm), and core refuses an accept without the ticks.

## Result checked on one real case
The two-file demo sample drafted with AI shows "Medium confidence: only 15 sample rows were checked", and Approve
stays off until the key, load pattern and personal columns items are ticked.

## Constraints
- decisions-log, tests-and-verify, thin-front-ends (all logic in `prism/core`), plain-language, company-free.
- No new dependency. The model's own rating may only lower the level.
- Keep the change narrow: a sensitive-data guard (masking before AI calls) is being built on the same features.

## Not in this intent
- When-to-use hints, a no-AI path, accept/edit/reject rates, a training mode.
- Model drafts in Requests and on the Models page.

## Open questions
- none
