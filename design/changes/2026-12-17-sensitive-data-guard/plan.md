# Plan: a sensitive-data guard before every AI call

- Spec: `./spec.md`
- Branch: `feature/prism-sensitive-data-guard` into `feature/prism-demo`

## Steps
1. Tests for value checks, shapes, the scheme and the guard (A1 to A4), then `sensitive_data.py`.
2. `Column.classification` and its dump test.
3. The last line in `llm._create` and the log fields (A5).
4. Onboarding and AI drafting (A6, A7), model agent and assistant (A8).
5. API and web (A9, A10); plain-language scan.
6. Decision D154, repo map, engines-and-providers skill, config example.
7. `make verify`, test record.

## Risks
- Name parts can flag a column that is not personal (a shape is still sent, so drafting keeps working); the
  scheme in config is where to tune it.
- The person's own question in the assistant loses an email it quotes, so the assistant cannot look one up.
