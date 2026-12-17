# Spec: a sensitive-data guard before every AI call

- Intent: `./intent.md` (approved 2026-12-17)
- Status: approved 2026-12-17
- Decisions: D154

## Design
- `prism/core/sensitive_data.py`: `Scheme` (labels lowest first with keep, mask or hide; `unlabelled`; name parts
  and value checks per label) parsed from `sensitive_data` in config, refused with the reason when broken;
  `Guard` (classify from spec labels, then names, then values; `rows`, `value`, `text`, `any`, `report`);
  `protect_request` (last line on every call); `view` for the API.
- `prism/core/spec.py`: `Column.classification` (optional, snake_case). Specs without labels dump unchanged.
- Callers: `ai_draft` (labels on the draft, masked rows and examples, scrubbed retries, labels only raised),
  `catalog.onboard_draft` (labels from names and values, with or without AI), `model_agent` (masked input rows),
  `assistant` (query rows, check samples, failed check samples, run logs; `guard` on the reply), `llm._create`
  (last line; `guard` on each AI log line), `ai_log` (`masked_columns`, `hidden_columns`, `replaced_values`,
  `guarded` total), `request_agent.sensitive_name` (same name parts).
- API `GET /api/sensitive-data`. Web: Sensitivity column in the spec editor, Settings > Sensitive data, a note on
  the AI draft panel and in the assistant, a "Sensitive data" column on the AI use page.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | values | checked | emails, card numbers (check digit), IBANs (check digits) and phones found; ids, dates, amounts and shapes not |
| A2 | test (python) | the example config, or no block | loaded | the same stand-in scheme; an organisation scheme replaces it; a broken block is refused with the reason |
| A3 | test (python) | a spec label, a name, values | classify | spec first, then name, then values, else unlabelled; audit, yes/no and count columns never flagged |
| A4 | test (python) | rows with an email and a card number | masked | the email keeps only its shape, the card is `[hidden]`, the report names columns only |
| A5 | test (python) | any AI call with an email, card or IBAN in a message or tool result | sent | none leaves; the log line names the masked columns and counts replacements, with no value |
| A6 | test (python) | a sample with emails and cards | onboarded without AI | the draft carries confidential and restricted labels on those columns |
| A7 | test (python) | the same sample | Draft with AI | the model sees shapes and `[hidden]` only; it cannot lower a label; a retry never quotes a value |
| A8 | test (python) | model inputs and assistant query results with an email | sent | masked; the person's own check keeps the value |
| A9 | test (vitest) | the spec editor and Settings | opened | a Sensitivity choice per column from the scheme; Settings lists labels and what the AI gets |
| A10 | test (vitest) | an AI call that masked columns | AI use page | a "Masked" badge naming the columns |
| A11 | manual | the running app | onboard the sample with AI off | labels shown in the editor; Settings > Sensitive data shows the scheme |
