# Spec: the agent rewrites old checks for the new columns

- Intent: `./intent.md` (draft; reviewed with the pull request)
- Status: draft; reviewed with the pull request
- Decisions: adds D202; relies on D145, D153, D154, D162, D201

## Design
- Spec fields: none.
- Core. `prism/core/check_rewrite.py` builds the model once and finds the checks that use columns that do not exist: rules, and
  worked examples whose expected columns or input columns are gone. Only these go to the agent. A check that runs and
  fails is never sent, because the check can be right and the table wrong.
- The agent sees the columns the table has, the SQL now, an earlier SQL that had the missing columns (when PRISM kept one), a few
  masked rows, and the checks. Personal values in the rules, the SQL and the engine messages are hidden too.
- For a rule, the agent writes the new rule and says which new column takes the place of each missing one. For a worked example it
  only says which column takes the place of which. PRISM puts the names in. So the agent never writes an expected value.
- PRISM checks each answer: the names exist, each missing column has an answer, the rule is not always true, and it runs. What is
  wrong goes back to the agent, at most twice. A new check that runs and fails does not go back, so the agent cannot bend a
  check until it passes.
- PRISM says how sure it is from facts: a missing column with no match, a condition where more than the names changed, a
  column or value the agent added or left out, a check that now fails, and how many tries it took. Only a check where the
  names changed and nothing else is "high", and only such a check is ticked at the start.
- Nothing is saved. The answer goes to the page. A rule keeps its name and its "Warn only" or "Stop the run". A worked
  example that is changed must be read by a person again (D162).
- API and CLI: `POST /api/domains/{domain}/models/rewrite-checks` with the spec. The AI use page gets the part "Old checks".
- UI. The box of D201 gets the button "Ask the agent to rewrite them". Below it, each check with before, after and the facts.
  "Use the picked ones" puts them in the draft. Undo covers these too.
- Evals: one golden case for the new AI step (D166).
- Engines: no change. The rewrite is tried on the local engine.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test, ui | rules and worked examples that use columns that are gone | the person asks the agent | each one comes back with a new check, or with a reason to remove it |
| A2 | test | a check that runs and fails | the person asks the agent | it is not sent and not changed |
| A3 | test | an answer with a wrong name, no answer for a column, or a rule that is always true | PRISM reads it | it goes back to the agent with the reason, and is left out if it stays wrong |
| A4 | test | a new check that runs and finds bad rows | PRISM reads it | it is shown as failing, and does not go back to the agent |
| A5 | test | a worked example | the agent rewrites it | only column names change. No value changes |
| A6 | test, ui | a rewrite that loses a part of the check | it is shown | it says which part is lost, is marked low, and is not ticked at the start |
| A10 | test, ui | a rewrite that changes more than the names | it is shown | it says so, names each new column, and is not ticked at the start |
| A11 | test | a rule or an engine message with a personal value | it goes to the agent | the value is hidden, and is not written into a check |
| A12 | test | a rewrite that repeats another check | it is shown | it is a removal that lists the lost parts. A "Warn only" check never takes the place of a "Stop the run" one |
| A13 | test, ui | the agent is working | the person looks at the page | every button and field that changes the model is off, and a line says why. They come back when the agent answers or fails |
| A14 | test, ui | suggestions on the page | another step is opened and Verify again | the suggestions and ticks are still there |
| A15 | test, ui | a failed worked example | Verify opens | the table says what the example tests, what its words mean, and what to do |
| A7 | test, ui | picked rewrites | the person uses them | the draft has the new checks, the tests run again, and Undo brings the old ones back |
| A8 | test, ui | no AI connection | the person asks the agent | a plain message says why, and the checks stay as they are |
| A9 | test, ui | a worked example whose input column is gone | Verify opens | it is in the box with the other old checks |

## Tests to write first
- A1 to A6, A8 to A12: `tests/test_check_rewrite.py`
- A1, A6 to A10, A13, A14: `web/src/pages/rewriteChecks.test.tsx`
- A15: `web/src/components/exampleDiff.test.tsx`

## Standards check
- thin-front-ends: core picks the checks, asks the agent and judges the answers. The page only shows and picks.
- plain-language: "No column takes its place", "This part is no longer checked".
- decisions-log: D202.
- specs-from-the-ui: no new spec field.

## Risks and rollback
- A rewritten check can mean something else than the old one. So the person sees both, with the facts, and picks.
- A rewrite can make a check weaker without a word. PRISM lists each lost column and each lost value itself.
- Rollback: revert the merge. No stored data changes.

## Not in this spec
- Checks that run and fail, and Fix with agent inside a request.
