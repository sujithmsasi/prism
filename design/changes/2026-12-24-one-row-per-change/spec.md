# Spec: read each asked change on its own row

- Intent: `./intent.md` (draft; reviewed with the pull request)
- Status: draft; reviewed with the pull request
- Decisions: adds D208; changes the model build limit of D163

## Design
- Spec fields: none.
- Core. A new build gets the asked changes as a list (`prism/core/asked_changes.py`), not only as text. Each has its number,
  its problem and its fix. The build keeps one result for each.
- A build made before this change has only the text. `old_rows`, `old_note` and `old_file` split it when it is shown.
- The note to the agent has each change on its own line. The agent starts each answer with the number of the point. A change
  that the agent does not answer is "Not sure".
- An AI eval case with three points checks that each one gets an answer.
- A second try with no usable AI answer does not replace the first try and its results.
- `ai_answered` on the build says that the AI did answer. Then the page does not ask anyone to fix the connection.
- `OUTPUT_LIMITS["model_draft"]` goes from 8,000 to 16,000. A call that may write more than 8,000 tokens may also take
  longer than the time setting, in the same measure.
- The time setting says this, on the Settings page and in `config.example.yaml`.
- API and CLI: no new route. A change has the new fields `id` and `problem`.
- UI. The list has a column for the number, the text and the result. One answer that is the same for all is said once.
- Engines: no change.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | ui, test | queued changes on several points, and no usable AI answer | they are sent to the agent | each point has its own row with number, problem, fix and result |
| A2 | ui, test | the same build | build.md opens | the table has one row for each point |
| A3 | ui, test | a build made before this change, with all points in one row | the request opens | it reads like A1 and A2, and the saved files are the same as before |
| A4 | test | points that end with a full stop or not | they are sent | every row ends with one full stop |
| A5 | test | an AI answer that names some of the points | the build ends | each answer is on its own point, and the others say "Not sure" |
| A6 | ui, test | an AI answer that was too long | the request opens | the page gives this reason, and does not say "Fix the AI connection" |
| A7 | ui, test | a note that names another queued point | it is sent with the points | the note and each point keep their own row |
| A8 | test | no change to the settings | a model build calls the AI | it may write 16,000 tokens and take twice the time setting |

## Tests to write first
- A1 to A5, A7: `tests/test_asked_changes.py`
- A1, A6: `web/src/pages/requests.test.tsx`
- A6, A8: `tests/test_ai_limits.py`

## Standards check
- thin-front-ends: core splits the text. The page only shows the rows.
- plain-language: "Fix asked for", "Answer", "Not sure".
- decisions-log: D208.

## Risks and rollback
- In a build made before this change, a person's own words that look like a numbered point can show as a point.
- On Bedrock, a model build holds more of the tokens-per-minute limit while it runs. `llm.output_limits.model_draft` sets
  it back.
- Rollback: revert the merge. No stored data changes.

## Not in this spec
- The text of a sent-back note in the timeline.
