# Design: one folder per change

PRISM is built in a six-stage loop. Each stage ends in a reviewed file, so the next stage (and the next person)
starts from something written down rather than from a chat (D105).

| Stage | Output | Who writes it | Checked by |
|---|---|---|---|
| Plan | `intent.md` | intent skill, from the owner's ask | the owner approves |
| Design | `spec.md` with acceptance lines | spec skill | the owner approves |
| Build | `plan.md`, then commits on a `feature/` branch, failing tests first | the builder | reviewer agent |
| Test | `test-record.md` and the `make verify` summary | verifier agent | a person reads it |
| Deploy | the pull request into `feature/prism-demo` (and, for domain repos, PRISM's PR there, gated by IRIS) | the builder | a person merges |
| Maintain | `analysis/repo-map.md` refreshed, decisions added, follow-up intents | comprehend skill | reviewer agent |

## Where things go
- `design/templates/`: `intent.md`, `spec.md`, `plan.md`, `test-record.md`. Copy, don't edit in place.
- `design/changes/<YYYY-MM-DD>-<slug>/`: the files for one change, committed on that change's branch. The slug is
  short and names the outcome (`2026-12-07-delivery-loop`).
- Standards the files must follow: `.claude/skills/`. Map of the code: `analysis/repo-map.md`.
- Decisions still go in `docs/decisions.md`; a change folder links to them by number and never replaces them.

## Rules that hold at every stage
- One intent, one outcome. Anything else is split off as a ticket under "Not in this intent".
- A check nobody saw run is recorded as **NOT OBSERVED**, never as a pass.
- Open questions name an owner and a date. In this repo the owner is a role (domain owner, platform owner, data
  steward); the person's name lives in the ticket, because this repo stays company-free.
- Small changes (a typo, a one-line fix with a test) may skip intent and spec; they still need `make verify`.
