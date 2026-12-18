# Intent: AI calls hold only the Bedrock limit they need, and the AI use page shows the limit used

- Date: 2026-12-18
- Owner: product owner for PRISM
- Status: approved 2026-12-18
- Ticket: none

## Problem
Every AI call without its own number asked for up to 16,000 output tokens. Bedrock holds input + max_tokens
against the tokens-per-minute limit when a call starts, so a few calls at once can be throttled even when their
answers are short. On Bedrock's invoke endpoint each output token of a Claude 5.x model also counts 10 times
against that limit. The AI use page shows tokens and cost, but not how much of the Bedrock limit PRISM used.

## Outcome
Each kind of call asks for what its longest good answer needs, from one table that config can change. An answer
cut at its limit is not used and says which setting to raise. The AI use page shows the Bedrock limit used, the
largest hold at a call's start, each call's limit, and answers cut short.

## Result checked on one real case
A review call on Bedrock invoke with Sonnet 5.5 (3,000 in, 1,000 cache write, 1,000 out) shows 14,000 tokens of
limit used and a hold of 8,000.

## Constraints
- engines-and-providers (no code assumes one provider), plain-language, thin-front-ends, tests-and-verify,
  decisions-log, company-free. No new dependency.

## Not in this intent
- Reading the account's real Bedrock limits or CloudWatch metrics.
- Throttling PRISM's own calls to stay under a limit.

## Open questions
- none
