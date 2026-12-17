# Intent: a sensitive-data guard before every AI call

- Date: 2026-12-17
- Owner: product owner for PRISM
- Status: approved 2026-12-17
- Ticket: none

## Problem
AI spec drafting sends sample rows and profile examples to the model as they are, and the assistant sends query
results and check samples the same way. Data reaching a model must be masked (D140), and no column says how
sensitive it is.

## Outcome
Every column can carry a sensitivity label from a scheme in config. Before any AI call, values of sensitive
columns are masked (shape only) or hidden, whatever feature sends them, and a last line inside `llm` removes any
email, card number or IBAN left in a message. The AI use page shows what was masked on each call, by column name.

## Result checked on one real case
A sample with shopper emails and card numbers is onboarded with "Draft with AI": the draft proposes labels for
both columns, the message sent to the model holds only `xxxxxxx9@xxxxxxx.xxx` shapes and `[hidden]`, and the AI
use page shows the call as masked.

## Constraints
- decisions-log, tests-and-verify, thin-front-ends, plain-language, company-free, engines-and-providers.
- No new dependency. Works for both providers. No value in the AI action log.
- The organisation's scheme is not known yet: the labels live in config only, never in code.

## Not in this intent
- A switch to send no sample values at all; unmasked values in a synthetic-only workspace; steward sign-off on
  labels; labels through model lineage (D101); labels at JDBC, Salesforce and CDC onboarding; AI confidence
  levels and the pre-accept checklist (separate change).
