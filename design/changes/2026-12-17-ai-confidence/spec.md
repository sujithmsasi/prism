# Spec: AI confidence and a check list before accepting

- Intent: `./intent.md` (approved 2026-12-17)
- Status: approved 2026-12-17
- Decisions: D153

## Design
- `prism/core/ai_review.py`: `combine` (lowest level wins, reasons that set it first, `needs_review` when low),
  `model_signal` (the model's own rating, only ever lowers), `draft_confidence`, `proposal_confidence`,
  `spec_checklist` (key, load pattern, personal or card columns, rules to confirm; `changed` against the live
  spec), `require_ticks`, `fix_review` (confidence and checks per Fix with agent option).
- `ai_draft`: the reply may carry `confidence`; the result gets `confidence` for an AI draft.
- `catalog`: `get_draft` returns `review` for an AI draft; `approve_draft(checked=...)` refuses until every item is
  ticked and keeps `review_checked`. `lifecycle.approve_draft` takes a `before` hook run under its lock.
- `assistant`: `propose_spec_change` takes `confidence` and `confidence_reason`; a proposal has `confidence` and
  `review`; `save_proposal_as_draft(checked=...)` refuses until every item is ticked.
- `request_fixes.plan` adds `confidence` and `checks` to each option; `change_requests.apply_fix(checked=...)`
  refuses until every check is ticked.
- API: `checked` on approve, proposal save and fix bodies. Web: `components/AiReview.tsx` (`ConfidenceBadge`,
  `useTicks`, `ReviewChecklist`) in the spec editor's AI panel, the assistant's proposal card and the Fix with
  agent popup.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | an AI draft whose key is the sample's key, checked on 30 rows | drafted | high, with the reasons |
| A2 | test (python) | a key picked from names, 5 rows, or a second try | drafted | medium, the reason first |
| A3 | test (python) | the model rates itself low (or high) | drafted | low and needs review (high adds nothing) |
| A4 | test (python) | an AI draft | approve with some or all items ticked | refused naming what is open; approved with all, ticks kept |
| A5 | test (python) | a rule-based draft | approve | no list, approved as before |
| A6 | test (python) | a spec with a personal column, a new load mode and a rule to confirm | check list | four items, changed ones marked |
| A7 | test (python) | an assistant proposal | from the spec only / after reading data / breaking / model unsure | medium / high / low / low |
| A8 | test (python) | a proposal | save without and with ticks | refused, then a draft |
| A9 | test (python) | a failed Verify line | Fix with agent | each option has a level and checks; doing it needs the ticks |
| A10 | test (python) | every reason and check list line | plain-language check | no long sentence, no hard word |
| A11 | test (web) | AI panel, proposal card, Fix popup | look and tick | level and reasons shown; the accept button is off until every box is ticked; the ticks go with the call |
| A12 | ui | the demo sample drafted with AI | open the editor | the level, its reasons and the check list read clearly |

## Tests to write first
- `tests/test_ai_review.py`; additions to `web/src/editor/ai.test.tsx`, `assistant.test.tsx`, `requests.test.tsx`.

## Standards check
- decisions-log (D153), tests-and-verify, thin-front-ends, plain-language, company-free.

## Risks and rollback
- People may tick without reading; the list is kept short (three or four items) so each one is read.
- Personal columns are found by name until the column classification of D140 exists.
- Rollback: revert the D153 commits; stored drafts keep an unused `confidence` and `review_checked`.
