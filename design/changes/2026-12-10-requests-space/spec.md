# Spec: build or change a model from a requirement through reviewed files

- Intent: `./intent.md` (approved 2026-12-10)
- Status: approved 2026-12-10
- Decisions: D134 (adds); relies on D47, D52, D85, D105, D132

## Design
- Spec fields: none. Requests are their own store, `warehouse/_prism/requests/<domain>/<REQ-n>/request.json` plus
  `intent.vN.md` and `spec.vN.md`. Templates in `prism/core/request_templates/{intent,spec}.md` (package data).
- Core: `change_requests` (create, list, get, file versions, send_message, answer_question, add_source,
  edit_file, submit_intent, accept with self-accept, send_back, resolve_flag, delete, open_count; stage checks in
  core), `request_agent` (analyse: catalog matching, layer guess, grain and timing from the words; brainstorm
  and draft_spec with the LLM in JSON mode and a rule-based fallback that fills the template headings; flags by
  rules), `work_items` (settings under `work_items:` in settings.local.yaml, mock stories and pages, mcp mode
  refuses plainly). `navigation.sidebar` adds `requests_open`; activity kinds `request_created`,
  `request_accepted`.
- API: `/api/domains/{d}/requests` (GET, POST), `/{id}` (GET, DELETE), `/{id}/messages`, `/{id}/questions/{q}`,
  `/{id}/sources`, `PUT /{id}/files/{file}`, `GET /{id}/files/{file}/{version}`, `/{id}/submit`, `/{id}/accept`,
  `/{id}/send-back`, `/{id}/flags/{f}/resolve`; `/api/request-templates`; `/api/work-items/stories`;
  `/api/settings/work-items` (GET, PUT from this machine only) and `/api/settings/work-items/{service}/test`.
- UI: side bar Build > Requests (first, with open count and tooltip); `RequestsPage` (start box with Jira picker,
  list); `RequestPage` (stage bar, file card with versions, diff and "Correct it", flags, stage actions, agent
  panel with option chips, assumptions, conversation, upload/paste/Jira/Confluence, timeline);
  Settings > Jira and Confluence; Models Describe box starts a request (Quick draft kept); "Change with a
  request" on a model.
- Engines: none.

## Acceptance

| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | ui | seeded domain, no LLM key | Requests > type "settled amount per merchant per day for the reconciliation team" > Start request | request page shows intent.md v1 by Agent (rule-based draft) with the words quoted, a mart model, matched inputs, and questions with answers to pick |
| A2 | ui | A1 | click an answer chip | intent.md v2 by Agent includes the answer; the question moves to answered |
| A3 | ui | A1 | Correct it, change the outcome, save with a note; then send a message | v3 by the person with the note; the agent keeps it and says so |
| A4 | ui | mock Jira | Start from Jira > FIN-102 > Start request | sources list FIN-102 and the linked Confluence page (mock); intent shows Ticket FIN-102 and the acceptance criteria |
| A5 | ui | A1 | Submit for review; Accept intent.md | stage Spec; timeline shows a self-accept; spec.md v1 cites star_schema and has acceptance lines; flags listed |
| A6 | ui | A5 | Accept spec.md with a flag open | button disabled with "Clear the open flags first" |
| A7 | ui | A5 | clear every flag; Accept spec.md | stage Plan; link "Build it on the Models page" |
| A8 | ui | Settings > Jira and Confluence | set Jira to MCP server with an https URL, Save, Test | saved; test says the MCP client is not built yet and to switch to Mock |
| A9 | test | `.docx` upload, 200 KB+ text, unknown request id, path-like id | API calls | refused with a plain message or 404 |
| A10 | test | LLM replies | create and accept | AI drafts used; unknown inputs dropped; a reply missing template headings falls back to rules with a notice |
| A11 | ui | Models page | type a need, press Enter; or Quick draft | Enter opens a new request; Quick draft opens a new model with the words |

## Tests to write first
- A1-A7, A9, A10: `tests/test_requests.py`
- A8: `tests/test_requests.py::test_work_items_settings_api`, `web/src/pages/requests.test.tsx`
- A11: `web/src/pages/modelsList.test.tsx`

## Standards check
- thin-front-ends: routes call `change_requests` and `work_items` only; stage checks and flags live in core.
- specs-from-the-ui: request files are edited in the page; model specs are still drafted on the Models page.
- engines-and-providers: LLM through `llm.complete`; a rule-based path when no provider is reachable.
- company-free: mock stories and pages are synthetic; no hosts or names; token by env var name only.
- decisions-log: D134 added; the Open list names the MCP client, uploads and later stages.
- tests-and-verify: pytest and Vitest above; make verify before the pull request.

## Risks and rollback
New store and pages only; nothing existing changes shape. The Models Describe box now starts a request (Quick
draft keeps the old path). Rollback: revert the branch; `warehouse/_prism/requests/` can be deleted.

## Not in this spec
Plan, build, verify, review and evidence, live; publishing request files; turnaround measures; enforced roles;
the real MCP client; Word and PDF uploads.
