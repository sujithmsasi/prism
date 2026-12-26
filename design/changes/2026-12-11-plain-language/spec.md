# Spec: plain English on every screen

- Intent: `./intent.md` (approved 2026-12-11)
- Status: approved 2026-12-11
- Decisions: D142

## Design
- `prism/core/plain_language.py`: `JARGON` (hard word to plain swap), `WRITING_RULES`, `check_text`,
  `with_writing_rules`. `prism/core/llm.py` `_create` adds the rules to every system prompt.
- `scripts/plain_language.py`: extracts JSX text and string literals from `web/src` (not tests) and messages
  raised in `prism/`; lists problems; `--update-baseline`.
- `tests/test_plain_language.py` + `tests/plain_language_baseline.json` (only shrinks).
- `.claude/skills/plain-language/SKILL.md`; CLAUDE.md working rule.
- `web/src/format.ts` `plainError`, used by `ErrorState` and the Models page.
- Rewritten text: Requests and the request page (flags, Build card, stage actions, Send back help), onboarding
  wizard, model designer and steps (join choices in plain words), and every other file the guard flagged.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | the UI and core error messages | guard runs | no file is over its baseline; only RequestPage has 2 (Verify lines, reworded on another branch) |
| A2 | test (python) | text with null, LEFT JOIN, SCD2, color, e.g., or 21+ words | `check_text` | flagged; explained or plain text passes |
| A3 | test (python) | any LLM call, string or block system prompt | `_create` | the writing rules are in the system prompt once |
| A4 | test (web) | "500: Internal Server Error", "Failed to fetch", a 422 field list | `plainError` | plain sentences, no status prefix |
| A5 | test (web) | a request in Verify | press Send back to Build | plain placeholder and an example in plain words; the hint says SQL is not needed |
| A6 | ui | request page in Verify, onboarding wizard | look | plain wording, no developer error text |

## Tests to write first
- `tests/test_plain_language.py`, `web/src/format.test.ts`, `web/src/pages/requests.test.tsx` additions.

## Standards check
- plain-language (new), decisions-log (D142), tests-and-verify, thin-front-ends, company-free.

## Risks and rollback
- The extractor reads text with patterns, not a parser: text split by `{...}` inside JSX is checked in pieces.
- Rollback: revert the D142 commits.
