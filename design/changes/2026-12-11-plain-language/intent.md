# Intent: plain English on every screen

- Date: 2026-12-11
- Owner: product owner for PRISM
- Status: approved 2026-12-11
- Ticket: none

## Problem
PRISM's text assumes an engineer is reading. A failed Verify line told the reader to send a note such as "keep
unmatched payments, left join", and many screens use words like grain, null, SCD2, orchestrator or "types are
inferred". Business owners and stewards who accept requests, and readers of English as a second language, cannot
act on that text.

## Outcome
Text on screen, errors and agent replies use short sentences and common words, with Indian English spelling. A
person can send a model back to Build in their own words. New jargon cannot slip back in unnoticed.

## Result checked on one real case
A request in Verify with a failing line: the page says what to do in plain words, the Send back box shows a plain
example, and no "500:" or developer error text reaches the screen.

## Constraints
- decisions-log, tests-and-verify, thin-front-ends (the word list and checker live in `prism/core`), company-free.
- The Verify check lines and "Fix with agent" are reworded on their own branch; this change leaves them alone.

## Not in this intent
- Translating PRISM into other languages.
- Renaming product nouns (spec, model, catalog) or code identifiers.

## Open questions
- none
