---
name: plain-language
description: Use whenever you write or change text a person reads in PRISM (labels, help, errors, flags, agent prompts and replies). Simple English anyone can follow, Indian English spelling.
---
# Plain language for every word on screen

Decision: D142. Code: `prism/core/plain_language.py` (word list, `WRITING_RULES`, `check_text`),
`scripts/plain_language.py` (scanner), `tests/test_plain_language.py` (guard), `web/src/format.ts` (`plainError`).

## Rule
- Write for a reader who is not a data expert and may read English as a second language, including readers in India.
- One idea per sentence. Keep a sentence under 20 words; aim for 15. The guard fails at 21.
- Use common words. Replace a data or engineering term with what it does, or explain it in brackets the first
  time: "Keep all rows, even with no match (left join)", "keeps every old version of a row (SCD2)".
- British spelling, as in India: colour, organise, analyse, cancelled, behaviour.
- Say what happened, why, and what to do next. Name the button: "Press Send back to Build".
- Every LLM call gets `WRITING_RULES` added to its system prompt in `prism.core.llm._create`; do not bypass it.

## Plain words
| Instead of | Write |
|---|---|
| null, non-null | blank, not blank |
| left join | keep every row from the first table, even with no match |
| inner join | keep only rows that match in both |
| grain | what one row is: "one row per payment" |
| SCD2 | keeps every old version of a row |
| upsert, dedupe | add or update, remove repeated rows |
| orchestrator | scheduler (Control-M) |
| ingest | load |
| traceback | error details |
| e.g., i.e. | for example, that is |
| utilise, prior to, in order to | use, before, to |
The full list, with every term the guard catches, is `JARGON` in `prism/core/plain_language.py`.

## Do
- Keep column, table, file and button names exactly as they are, in code style (`card_token`).
- Show a worked example in plain words where a person must write something: "For example: Payments without a
  card are missing. Please keep them."
- Let the agent turn plain words into SQL or spec changes; never ask a person for SQL or a join type.
- Show errors through `ErrorState` or `plainError`, so "500:" prefixes and developer messages do not reach people.
- Run `python scripts/plain_language.py <file>` on the files you changed.

## Do not
- Use idioms, slang or American spelling ("heads-up", "ballpark", "color").
- Add a hard word to the screen without an explanation in brackets.
- Add a file to `tests/plain_language_baseline.json`, or raise a number in it; lower it when you fix text.
