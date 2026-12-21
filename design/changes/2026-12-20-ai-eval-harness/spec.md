# Spec: AI eval harness

- Intent: `./intent.md` (approved 2026-12-20)
- Status: approved 2026-12-20
- Decision: D166. How to: `docs/ai-evals.md`

## Design
- `evals/golden/<case>.yaml`: feature, input, expect, optional stand-in answers (`stub`), floor (`min_score`).
- `prism/core/evals.py`: loads cases, runs each in a throwaway copy of the specs, scores checks by rules, records
  the run in `ai-evals.jsonl` beside `ai-calls.jsonl`, compares with the last run of the same provider and model.
- `llm.stubbed(responder)`: inside the block every AI call goes to the responder; the writing rules, the
  sensitive-data guard and the AI use log still run.
- `assistant.chat(..., llm=None)` accepts the eval's LLM settings.
- `ai_log.calls(eval_run=...)`: eval calls are tagged and left out of the AI use totals unless asked for.
- CLI `prism eval` (`--live`, `--feature`, `--case`, `--repeat`, `--against`, `--no-record`, `--fail-on-worse`,
  `--json`); `make eval`, `make eval-live`; `scripts/verify.py` step "AI evals (stand-in AI)".
- API `GET /api/ai-evals`; web: "AI test runs" card on the AI use page.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | the golden set | it loads | every AI feature has a case; ids are unique |
| A2 | test (python) | the stand-in AI | the whole set runs | every case scores 1.0, result PASS |
| A3 | test (python) | a draft with a wrong key and text amounts | scored | key and types drop, the case is below its floor |
| A4 | test (python) | the AI's answer is not used (fallback) | scored | the case scores 0 and says why |
| A5 | test (python) | a fix that keeps the bug | scored | "failed line now holds" is 0 |
| A6 | test (python) | a model with the wrong join | scored | row count and matching rows drop |
| A7 | test (python) | an assistant answer without the facts | scored | tools, facts and wrong claims all drop |
| A8 | test (python) | a proposal that changes the wrong column | scored | the proposal checks fail |
| A9 | test (python) | two recorded runs, the second worse with a changed prompt | compared | the case is marked worse; the prompt change is named |
| A10 | test (python) | an eval run | the AI use page reads calls | eval calls are not in the totals |
| A11 | test (python) | no AI connection | `--live` | the run does not start and says why |
| A12 | test (python) | the CLI | a case is below its floor / unknown | exit 1 / exit 2 |
| A13 | test (web) | recorded runs | the AI use page | runs, results and the checks that fell short show |
| A14 | make verify | this branch | verify runs | "AI evals (stand-in AI)" is PASS |
| A15 | live run | Anthropic or Bedrock | `make eval-live` | scores recorded and shown | 
