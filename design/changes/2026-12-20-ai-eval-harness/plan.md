# Plan: AI eval harness

- Spec: `./spec.md`

## Steps
1. `llm.stubbed` and `assistant.chat(llm=...)`, with tests.
2. `evals.py` and the golden set: two object drafts, two model builds, two Fix with agent cases, four assistant
   questions. Stand-in answers are built from the reference spec or model where they can be, so they do not go stale.
3. Recording and comparison, `ai_log` filter for eval calls.
4. CLI, Makefile, verify step.
5. API and the AI test runs card, with Vitest.
6. D166, `docs/ai-evals.md`, repo map, tests-and-verify skill.
7. `make verify`; the first live run is for the owner of the AI connection to make.
