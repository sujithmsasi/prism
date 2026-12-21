# Intent: a fixed set of AI test cases shows when a model or prompt change makes PRISM's AI worse

- Date: 2026-12-20
- Owner: product owner for PRISM
- Status: approved 2026-12-20
- Ticket: slice C of the AI readiness plan (gap "AI evals")

## Problem
PRISM's AI drafts object specs, builds request models, fixes failed Verify lines and answers questions. A new model,
a new prompt, a skill change or a change in what PRISM does with an answer can make these answers worse, and
nothing would say so. The tests replay fixed replies, so they prove the code, not the answers.

## Outcome
- A small golden set of inputs with known good answers covers the four AI features.
- Each answer gets a score from rules, case by case, the same way every time.
- `make eval` runs the set with a stand-in AI (no key, no cost) and is part of `make verify`.
- `make eval-live` runs it with the real provider (Anthropic or Bedrock) from Settings.
- Each run is kept beside the AI use log and compared with the last run of the same model, so a drop shows.

## Constraints
- tests-and-verify, plain-language, decisions-log, thin-front-ends, company-free, engines-and-providers.
- No new dependency. Synthetic data only.

## Not in this intent
- A model as judge. Cases that need judgement wait until rules cannot score them.
- Running live evals in pull request checks (needs a key in CI).
- Sending eval results to IRIS as release evidence.

## Open questions
- Floors per model once live scores are measured (owner: platform owner, after the first live runs).
