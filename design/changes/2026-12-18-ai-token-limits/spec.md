# Spec: output limits per call and Bedrock limit use

- Intent: `./intent.md` (approved 2026-12-18)
- Status: approved 2026-12-18
- Decisions: D163

## Design
- `prism/core/llm.py`: `OUTPUT_LIMITS` by feature (object draft 12,000; model draft, spec, examples 8,000; intent,
  plan 6,000; review 4,000; check help 1,500; connection test 1,024; others 4,000; the assistant keeps 16,000);
  `output_limit()`; `complete` and `converse` use it when the caller names none; `llm.output_limits` and
  `llm.burndown` in config.yaml; a reply that stops at `max_tokens` raises a plain error naming the setting.
  The call sites drop their own numbers, so the table is the one place.
- `prism/core/ai_log.py`: `BURNDOWN` (from the Bedrock model cards: Opus, Sonnet, Haiku 5.5 and Fable 5.2 are 10,
  Sonnet 4 is 5), `burndown_of`, `quota_use`; each call line has `endpoint`, `max_tokens`, `reserved_tokens`,
  `quota_tokens`, `burndown`; totals add `quota_tokens`, `quota_calls`, `bedrock_calls`, `reserved_max`,
  `cut_short`. Mantle and the Anthropic API get no burndown; an unknown rate is not guessed.
- `web/src/pages/AiUsePage.tsx`: a Bedrock limit used tile (only with Bedrock calls), a cut-short callout, and
  Limit and Bedrock limit used columns on the calls table.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | each feature | a call with no number | asks for its table limit; none is 16,000; a named number wins |
| A2 | test | config.yaml with `output_limits` and `burndown` | load | good numbers kept, bad ones dropped, limit changes |
| A3 | test | a reply that stops at its limit | complete | plain error naming `llm.output_limits.<part>`; counted as cut short |
| A4 | test | Bedrock invoke, Sonnet 5.5 | a call | limit used = input + cache writes + output x 10; hold = input + writes + limit |
| A5 | test | Bedrock mantle; Anthropic API | a call | no burndown; mantle still shows the hold |
| A6 | test | model ids | rate | Bedrock ids map to the table, config wins, unknown is none |
| A7 | test | two calls | totals | limit used summed, largest hold, cut short count |
| A8 | test | a failed Bedrock call | logged | its limit and no use |
| A9 | test (web) | Bedrock calls | AI use page | tile, columns, cut-short callout and badge |
| A10 | test (web) | mantle; Anthropic calls | page | "Separate limits"; no Bedrock column for Anthropic |

## Tests to write first
- `tests/test_ai_limits.py` (A1-A8), `web/src/pages/aiUse.test.tsx` (A9-A10).

## Standards check
- decisions-log (D163), engines-and-providers, plain-language, thin-front-ends, tests-and-verify, company-free.

## Risks and rollback
- A limit set too low cuts good answers; the cut is said plainly and shown on the page, and config raises it.
- Rollback: revert the D163 commits; old log lines without the new fields still read.
