# AI evals: is PRISM's AI still good? (D166)

PRISM's AI drafts object specs, builds request models, fixes failed Verify lines and answers questions in Ask PRISM.
A new model, a new prompt or a change in what PRISM does with an answer can make these answers worse. The AI evals
ask the AI a fixed set of questions with known good answers, score each answer, and compare the scores with the
last run. A drop shows up as a number, not a feeling.

## Run it

| Command | What answers | Cost | When |
|---|---|---|---|
| `make eval` (or `python -m prism eval`) | a stand-in AI that gives the known good answer | nothing | any time; `make verify` runs it |
| `make eval-live` (or `python -m prism eval --live`) | the AI in Settings > LLM connection (Anthropic or Bedrock) | real tokens, about 15 to 25 AI calls | before and after a change of model, prompt or skill |

Useful options (add after `python -m prism eval`, or in `make eval-live EVAL_ARGS="..."`):

- `--feature object_draft|model_build|fix_with_agent|assistant|glossary|rewrite_checks|review_points`: one part of PRISM only.
- `--case <id>`: one case (repeat the option for more).
- `--repeat 3`: run each case three times and average. Live answers vary, so use this before you trust a drop.
- `--against <run id>`: compare with that run, for example the last run of another model.
- `--fail-on-worse`: exit 1 when a case dropped since the last run, not only when it is below its floor.
- `--no-record`: do not keep the run. `--json`: print the whole run.

The stand-in run proves that the golden set, the scoring and PRISM's code around each AI call still work. It does
not say how good the real AI is: only a live run does.

## Read the result

```
PASS         draft-adyen-settlement    0.92 (floor 0.75)
WORSE        build-card-transaction    0.70 (floor 0.60) (-0.25)
                                        - same rows as the known good model: 0.50, 50% of rows match on 11 columns
BELOW FLOOR  ask-reprocess             0.40 (floor 0.80)
------------------------------------------------------------------------------
Score 0.78 over 10 cases; 18 AI calls, about $0.41; 95s
Compared with run 3f2a9c1b7d20 of 2026-12-19T08:00:00+00:00
Prompts changed since then: Build the model
RESULT: FAIL
```

- Each case scores 0 to 1. Lines under a case are the checks that fell short, with what the eval saw.
- **BELOW FLOOR**: the case scored under its `min_score`. The run fails (exit 1).
- **WORSE**: the case dropped by more than 0.1 since the run it is compared with.
- **Prompts changed**: the parts of PRISM whose fixed prompt or skills changed since that run, so you know where a
  change in score may come from.
- If the AI's answer was not used at all (PRISM fell back to its own rules), the case scores 0.
- With `--repeat`, a case shows each run's score in brackets, and the checks listed are from its weakest run.

Runs are kept in `ai-evals.jsonl` in the app log folder, beside the AI use log. The AI use page lists them under
**AI test runs**; click a run to see each case. The AI calls of a live run are in the AI use log tagged with the
run, and are left out of the AI use totals, so the page still shows how people use the AI.

## What is scored

| Part of PRISM | Cases | How a good answer is known | Checks |
|---|---|---|---|
| Object drafts | `draft-*` | a reviewed spec (`reference_spec`) or columns written in the case | key, types, column names, required, patterns, sensitivity labels, a business rule, first try, plain English |
| Build the model | `build-*` | a reviewed model in `specs/<domain>/models/` (`reference_model`) | builds, key, output columns, row count, same rows as the known good model, first try, plain English |
| Fix with agent | `fix-*` | the same, plus the broken SQL and the failed line | as above, plus the failed line's check returns no rows, and the agent says what it changed |
| Ask PRISM | `ask-*` | facts, tools and (for a change) the expected proposal | looked it up, facts in the answer, no wrong claims, the proposal changes only the asked column, plain English |
| Glossary drafts | `glossary-*` | words of the SQL and the last word of a term, written in the case | every description, calculation and term, the calculation says what the SQL does, no draft refused, plain English |
| Old checks | `rewrite-*` | the column that takes each place, and the checks that can only be removed, written in the case | the right columns, no made up check, the new checks pass, plain English |
| Closing review points | `points-*` | the points a change to a reviewed model fixed, written in the case | open points stay open (counts most), fixed points are closed, plain English |

Model answers are compared by running both SQLs on the same synthetic sample rows and comparing the rows. Scores come
from rules, never from another model, so the same answer always gets the same score.

## Add a case

One YAML file in `evals/golden/`, named after its `id`. Copy the closest case and change it.

```yaml
id: draft-demo-payouts          # same as the file name
feature: object_draft           # object_draft | model_build | fix_with_agent | assistant | glossary | rewrite_checks | review_points
title: Draft the spec for the demo payouts file
input: {...}                    # what a person gives; see the cases of the same feature
expect: {...}                   # what a good answer must have
stub: [...]                     # optional: the stand-in AI's answers for make eval
min_score: 0.75                 # the floor
```

- Object drafts and model builds build their stand-in answer from the reference, so they need no `stub`.
- Glossary and review point cases need a `stub`: the JSON object a good answer would give.
- Ask PRISM cases need a `stub`: the tool calls and the final text a good answer would give. A spec change can use
  `spec_yaml: {from_live: {domain, object, column, set}}` instead of a whole spec. A case on knowledge notes names
  the starter notes it needs under `input.approved_notes`, because the workspace of an eval starts with no notes.
- Synthetic data only: a file under `data/` or `sample_generator: adyen_settlement`.
- Set the floor from a live run (D174): the case's score less 0.1, rounded down to 0.05, kept between 0.7 and 0.9.
  Note in the case file which run the floor came from. Never lower a floor to get green.
- Good sources for new cases: an answer a person sent back (the AI use log shows them), and every bug an AI answer
  caused.
