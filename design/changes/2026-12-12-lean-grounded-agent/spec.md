# Spec: a leaner, grounded agent

- Intent: `./intent.md` (approved 2026-12-12)
- Status: approved 2026-12-12
- Decisions: D145

## Design
- `prism/core/llm.py`: `prepared_system` (writing rules + one cache mark after the fixed part), `_cache_tail` for
  the assistant's loop, `_create` writes each attempt to the AI action log; `LLMSettings.prompt_cache`, `prices`,
  `log_dir` from config.
- `prism/core/ai_log.py`: call, result and outcome lines in `<log dir>/ai-calls.jsonl`; `scope`, `result`,
  `outcome`, `calls`, `totals`, `summary`; list prices with config override.
- `prism/core/grounding.py`: `sql_problems`, `table_problems`, `columns_read`, `columns_needed`,
  `example_problems`, `model_problems` (sqlglot).
- `prism/core/context_budget.py`: `json_text`, `sample_rows`, `catalog_lines`, `audit_columns`.
- Callers: `model_agent` (grounded retries, budgeted inputs), `request_delivery` (examples with retries and only
  the columns the model reads, suggested checks, plan checks, Build notice, review without example rows),
  `request_agent` (catalog in focus), `change_requests` (scope per request stage, Accept and Send back outcomes,
  `ai_use` on the request), `ai_draft`, `assistant`, `settings_store` (feature tags).
- API `GET /api/ai-use`; web: `AiUsePage`, side bar item, request page line.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | any LLM call, string or block system prompt | sent | rules once, one cache mark on the fixed part, a changing block after it; tool loop marks the last block |
| A2 | test (python) | a call with usage | complete | one log line with feature, request, stage, tokens, cache, cost, time; no prompt text |
| A3 | test (python) | a request | the agent works, a person accepts | calls carry request and stage; earlier calls show accepted; the request shows its total |
| A4 | test (python) | a worked example that leaves out `updated_ts`, which the model orders by | grounding | it is named; with `updated_ts: null` it passes |
| A5 | test (python) | the examples agent leaves out a join column | draft examples | the agent is asked again with the reason and the corrected example is kept; still wrong after two corrections, dropped and said |
| A6 | test (python) | a suggested check reading a table that does not exist | suggest | asked again once, then the rules' query with the reason |
| A7 | test (python) | sample rows and a large catalog | budget | audit columns left out unless named, values cut, rows fit; focus objects first with every column |
| A8 | test (web) | AI use data | open the page | totals, parts of PRISM, calls with Used / Asked again / Not used and Accepted / Sent back, reasons on hover |
| A9 | ui | AI use page and a request with AI calls | look | readable totals and table; the request line links to its calls |

## Tests to write first
- `tests/test_ai_use.py`, `web/src/pages/aiUse.test.tsx`, a `requests.test.tsx` addition.

## Standards check
- decisions-log (D145), tests-and-verify, thin-front-ends, plain-language, company-free.

## Risks and rollback
- Grounding reads SQL with sqlglot; SQL it cannot read is not judged (running it gives the real error).
- A rule too strict for real models would cause retries: the AI use page shows the reasons, so it can be tuned.
- Rollback: revert the D145 commits; the log file can be deleted at any time.
