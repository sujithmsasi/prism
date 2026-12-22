# Spec: publish a JSON object to the domain repository

- Intent: `./intent.md` (approved 2026-12-22)
- Status: approved 2026-12-22
- Decisions: adds D180; relies on D97, D107, D113, D178

## Design
- Spec fields: none change.
- Core: `job_bundle.json_block` writes the `json` section. `json_split` joins the adapters that use D97's stack, with a
  longer time limit and more disk for the Lambda. `HELD_BACK` names the adapters that cannot be published before the
  job's LUMEN can run them. `domain_publish._json_text` explains the job in the pull request.
- Config: `runtime.json_split` for the time limit and the number of parts at the same time; part sizes from `json_files`.
- API and UI: the publish preview names which of its messages stops the publish (`refusal`). The others are shown as
  things to check.
- Engines: no change to local or Spark runs.

## Acceptance

| # | Kind | Given | When | Then |
| --- | --- | --- | --- | --- |
| A1 | ui | `customer` on a link with a LUMEN older than 0.8.0 | open the publish preview | spec, job settings and stack are shown, with the reason; the button to open a pull request is off |
| A2 | ui | the same link on LUMEN 0.8.0 | open the preview | it can be published, and the notes name the job role's extra rights and exit code 42 |
| A3 | test | the older release | publish through the API | refused with the same reason |
| A4 | test | a JSON object | render the job settings | `json` and `split` sections as in `docs/json-files.md`; parts and index outside the landing folder |
| A5 | test | a CSV, CDC or database object | render or pick `json_split` | its job settings do not change, and picking `json_split` is refused |
| A6 | test | the stack | cfn-lint and PRISM's pull request checks | both pass |
| A7 | test | wrong or too large limits in `config.yaml` | render | a wrong value gives the default and a too large one is cut; the Lambda always has two minutes left to save its place |
| A8 | test | a run group with a JSON object in it | preview or publish the group | refused with the reason, and no pull request |
| A9 | test | a published JSON job, and the domain's LUMEN set back to an older release | publish another object | refused; the message says to pin the JSON job first |

## Tests to write first
`tests/test_json_publish.py`, one test or more for each line.

## Standards check
- deploy-through-iris: only files for a pull request
- decisions-log: D180
- company-free: names come from the domain, system and object; buckets are parameters
- plain-language: `scripts/plain_language.py`

## Risks and rollback
- LUMEN may ask for changes in the `json` section. Nothing is published before 0.8.0, so it can still change freely.
- "Start one job" in the GitHub Actions workflow does not start a JSON job, because nobody watches that call.

## Not in this spec
The intent's list.
