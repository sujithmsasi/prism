# Spec: every change ends in reviewed files and one verify result

- Intent: `./intent.md` (approved 2026-12-07)
- Status: approved 2026-12-07
- Decisions: D105

## Design
- `.claude/skills/`: 12 standard skills and 3 stage skills (comprehend, intent, spec), each with `name` and
  `description` front matter and under 70 lines.
- `.claude/agents/reviewer.md` (read-only tools) and `verifier.md` (writes only the test record).
- `analysis/repo-map.md` and `analysis/README.md`.
- `design/README.md`, `design/templates/{intent,spec,plan,test-record}.md`, this change folder.
- `scripts/verify.py`, `scripts/scrub_check.py` (replaces `scrub_check.sh`), `make verify`, `make scrub --strict`.
- CLAUDE.md: delivery loop section, verify-and-paste rule, failing test first for bugs.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | cli | a fresh clone of the branch, `make setup` done, no `web/node_modules` | `make verify` | web deps are installed, every required check is PASS, last line `RESULT: PASS (n not observed)`, exit 0 |
| A2 | test | `.scrub-patterns` saved with CRLF endings and a blank line | the scrub check runs | the patterns match case-insensitively and the blank line matches nothing |
| A3 | test | a `.env` committed under `web/` | the scrub check runs | it fails and names `web/.env` |
| A4 | test | `--skip-web` | verdict is computed | `RESULT: INCOMPLETE`, exit 2 |
| A5 | test | a Python module in `prism/core` missing from the repo map | `tests/test_sdlc_kit.py` runs | the test fails and names the module |
| A6 | cli | the person's Windows clone | `python scripts/verify.py` | `RESULT: PASS` with Windows in the header |

## Tests to write first
- A2, A3: `tests/test_scrub_check.py`
- A4: `tests/test_verify.py::test_a_required_check_not_observed_is_never_a_pass`
- A5: `tests/test_sdlc_kit.py::test_repo_map_names_every_module`

## Standards check
- company-free: templates name roles; the scrub check scans its own repo in a test.
- decisions-log: D105, next number after D104.
- tests-and-verify: failing tests are commit 1.

## Risks and rollback
- `scrub_check.sh` is removed; anything calling it directly breaks. Only the Makefile did. Rollback: revert the PR.
- `make verify` runs `npm ci` when deps are missing, which needs network access to the npm registry.
