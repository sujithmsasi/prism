# Intent: every change ends in reviewed files and one verify result

- Date: 2026-12-07
- Owner: platform owner (PRISM)
- Status: approved 2026-12-07
- Ticket: none

## Problem
"Each stage should produce a reviewed file, the team's standards should live in skills, and before saying done
the agent should run verify and paste the output." Today the standards are spread over CLAUDE.md, 104 decisions
and project notes; `make test` silently skips the UI tests when `web/node_modules` is missing, and `make scrub`
misses patterns on Windows because of CRLF line endings. A reviewer cannot tell what was really run.

## Outcome
A contributor (person or agent) can take a change from intent to pull request using written standards,
templates and two checking agents, and ends with one `make verify` result that works on a fresh clone and on
Windows.

## Result checked on one real case
This change itself: a fresh clone of the branch, `make setup` then `make verify`, ends `RESULT: PASS` with the
skipped Spark tests and the missing `.scrub-patterns` shown as NOT OBSERVED; its test record is
`./test-record.md`.

## Constraints
- company-free: no people names in templates; open questions name roles.
- git-workflow: `feature/prism-ai-sdlc` off `feature/prism-demo`, no tool attribution.
- tests-and-verify: failing tests committed before the fixes to the scrub check.
- No new dependencies: `scripts/verify.py` and `scripts/scrub_check.py` use the standard library only.

## Not in this intent
- As a platform owner, I can see `make verify` run on every pull request in CI, so the pasted summary becomes a link.
- As a contributor, I can fix `skills/platform-standards/SKILL.md` and CLAUDE.md's engine line to match D58 and D64.
- As a contributor on Windows, I can run the Spark tests inside `make verify` when Java is present.

## Open questions
- OQ1 Should the Windows `python scripts/verify.py` run be part of every PR, or once per release? -> platform owner, 2026-12-14
