# Spec: a request follows the reviewer's corrections and today's catalog

- Intent: `./intent.md` (approved 2026-12-18)
- Status: approved 2026-12-18
- Decisions: D160

## Design
- `request_agent.intent_title`, `intent_model`: read a person's edit of intent.md (title line, `- Model:` line, or
  one renamed snake_case name). The intent template gets a `- Model:` header line; PRISM fills it.
- `change_requests._take_intent_edit` on every intent edit; `_accepted_intent_edit` before the spec, plan and
  build turns (requests accepted before D160). `model_from: person` stops the agent overwriting the name.
- `request_agent.catalog_check` + `change_requests._catalog_turn` before the spec, plan and build turns: inputs
  that still exist plus catalog names in the people's words; open "not in the catalog" questions answered by
  PRISM once every name is there. A build that saved nothing forgets its name.
- `draft_spec`: PRISM's facts (`_spec_facts`) open the design agent's message; `_spec_head` writes title,
  model, layer and accepted date on the spec. Concerns that repeat an open question are dropped.
- `flags`: one `open_question` flag per open question, keyed by its id; deciding it with words answers the
  question, Undo clears that answer.
- `object_card.card` + `GET /api/domains/{domain}/catalog-card/{ref}?column=`; `CatalogNames.tsx` turns names
  in flags, questions and Markdown files into chips and shows the side panel.
- `_accept_block` at Build: no model saved by a failed build blocks Mark build ready. `WHOSE_STEP` on the
  request page names who acts at Plan, Build and Verify.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | a steward edits the intent's title and Model line | accept | request title, spec title and spec Model are the steward's |
| A2 | test (python) | an old request: steward renamed the table in the text only | accept | the spec takes the new title and name |
| A3 | test (python) | an input onboarded while the intent waits | accept | it is an input, its question is answered by PRISM, no flag for it |
| A4 | test (python) | an open question and an agent concern asking the same | accept with AI | one flag; the AI message has PRISM's facts |
| A5 | test (python) | an answer typed on an open-question flag | resolve, then undo | the question has the answer, then not |
| A6 | test (python) | Build with a gone input and a failed build's old name | accept plan, rebuild | the gone input left out; the build saves the accepted name |
| A7 | test (python) | a catalog name, a wrong column, a wrong name | card | columns, closest names, loads by engine, masked sample |
| A8 | test (web) | a flag naming a table and a missing column | click the column | panel shows the column is missing, closest name, Spark load, masked note, query link |
| A9 | test (web) | a name not in the catalog | click | "not in this domain's catalog" with closest names |
| A10 | test (python) | a build that made no model | accept | refused with the build's error; can_accept is false |
| A11 | test (web) | Build with that block | render | Mark build ready is off, the reason shows, and the page says it is the engineer's step |
