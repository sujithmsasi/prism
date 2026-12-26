# Spec: a skill list with details, and eleven more skills

- Intent: `./intent.md` (draft; reviewed with the pull request)
- Status: draft; reviewed with the pull request
- Decisions: adds D221; relies on D52, D132, D142, D166

## Design
- Spec fields: none. `agent.skill` on a model is the name of the chosen skill, as before.
- Skill files (`prism/core/model_skills/*.md`). The front matter gains fields that a person reads:
  `use_when` (one sentence), `needs` (one sentence), `gives` (a short list of what the draft will have),
  `example` (words to start from), `min_inputs` (how many tables it needs, 1 when left out) and `order` (its place
  in the list, 100 when left out). The body stays the instructions for the model.
- The five skills that were there keep their body, word for word. They gain the new fields.
- Eleven new skills:
  - base: `clean_one_source`, `header_with_lines`
  - base and master: `stack_sources`, `find_problem_rows`
  - master: `find_duplicates`, `transaction_master`
  - mart: `period_summary`, `period_compare`, `running_total`, `report_table`, `top_in_group`
- No skill for code lists, for the value of a past day or for numbers as keys. A model has settings for these
  (D214, D216, D218), and SQL from the agent would do the same thing a second way.
- Core. `model_agent.list_skills` reads the new fields and sorts by `order`, then by title. A skill file with a
  wrong field stops the list with a message that names the file.
- Requests. `request_agent.draft_spec` lists the five skills it listed before (`SPEC_SKILLS`), so the prompt of a
  request's spec does not grow. One line of it changes: the description of `star_schema` no longer says "grain",
  because the page shows it. A request is still built with one skill for each layer (`LAYER_SKILL`).
- API and CLI. `GET /api/model-skills` returns the new fields, and the message of a wrong skill file as a 422. No new route.
- UI. `web/src/pages/SkillPicker.tsx`, used by the "Ask the agent" tab in `ModelDesigner.tsx`:
  - one "Skill" list with the skills of the model's layer, each with its one-line description;
  - under it, the chosen skill: "Use it when", "It needs", "What you get" and "For example";
  - "Use this example" puts the example in the box "What should the model do?" while the person has typed nothing;
  - a note when the model has fewer tables than the skill needs;
  - "Show what the agent is told" opens the instructions.
  A model that was drafted before opens with the skill it was drafted with.
- Engines: no change.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test, ui | a new base model | Build opens | one "Skill" list is shown with seven skills, and "Conform and join" is chosen |
| A2 | test, ui | the Skill list | another skill is chosen | "Use it when", "It needs", "What you get" and "For example" show the text of that skill |
| A3 | test, ui | an empty box "What should the model do?" | "Use this example" is pressed | the box has the example of the chosen skill, and the draft is asked with that skill and that text |
| A4 | test, ui | words typed in the box | another skill is chosen | the typed words stay, and "Use this example" is not offered |
| A5 | test, ui | a model with one table | a skill that needs two tables is chosen | a note says how many tables it needs and how many are chosen |
| A6 | test, ui | a master model, then a mart model | Build opens | the list has six skills for each, and only skills of that layer |
| A7 | test | every skill file | the list is read | each has all the fields, a body, a known layer, and text that passes the plain-language check |
| A8 | test | each new skill | SQL written the way the skill says runs on DuckDB and is turned into Spark SQL text | it runs, its key has no blank and no repeat, and no amount is a double. Rows with blank or repeated values have tests of their own. Nothing runs on Spark |
| A9 | test, ui | a model drafted with "Reconcile two sources" | its page opens on "Ask the agent" | that skill is chosen |
| A10 | test | a request | its spec is drafted | the prompt lists the same five skills as before |
| A11 | test, ui | a skill file with a missing field | the list is read | an error names the file and the field, and the page shows it |

## Tests to write first
- A1, A6, A7, A10, A11: `tests/test_model_skills.py`
- A8: `tests/test_model_skills.py::test_the_sql_of_each_skill_runs`, and the tests under "Rows that the seeded sample does not have"
- A1 to A6, A9, A11: `web/src/pages/skillPicker.test.tsx`

## Standards check
- plain-language: every field a person reads passes `check_text` in a test. The instructions for the model are
  shown only after "Show what the agent is told".
- thin-front-ends: the page shows what `GET /api/model-skills` returns. No skill text lives in the browser.
- tests-and-verify: the bodies of the five earlier skills do not change, so their answers do not change. The new
  skills have no live AI test run yet (see the test record).
- decisions-log: D221.
- company-free: examples use the public settlement report and plain words such as merchant and payment.

## Risks and rollback
- A new skill can give a weak draft with a real AI model. PRISM runs the SQL before it shows a draft, and a person
  previews and approves it. The golden cases of the AI tests use the three first skills, which do not change.
- The fingerprint of the model-build prompt changes once, because there are more skills. From now on it covers the
  name, the title and the instructions of each skill, and not the fields that only the page shows.
- One skill file with a wrong field stops the whole list, also for a request. The files come with PRISM, and a test
  reads every one.
- Rollback: revert the merge. A model keeps `agent.skill` as text; with an unknown name the page chooses the first
  skill of the layer.

## Not in this spec
- A skill written from the page, or kept for one domain.
- A request that chooses its skill.
- Refusing a skill that does not fit the layer in the API.
- Golden cases for the new skills. The AI tests build each case with the first skill of its layer
  (`evals.py`, `LAYER_SKILL`), so a case cannot name a skill yet, and each case needs a reference model.
