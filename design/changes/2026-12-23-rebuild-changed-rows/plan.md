# Plan: a model builds only the rows that changed

- Spec: `./spec.md` (approved 2026-12-23)
- Branch: `feature/prism-model-merge`, then one branch for each later part
- Each part is one pull request into `feature/prism-demo`

## Parts, in order

| Part | What a person gets | Acceptance lines |
|---|---|---|
| 1. Merge on Spark | Models with `pattern: merge` write only new and changed rows, with a quick merge | A1, A2 |
| 2. Rebuild changed rows | The setting, the check, the run text, and publish that waits for LUMEN | A3 to A17 |
| 3. Models that follow models | A master builds only what changed in its base tables | A18 |
| 4. Table format choice | Iceberg format 2 or 3 for each object and model, with a clear warning | own intent |

Parts 1 to 3 are this spec. Part 1 is useful alone, also for models that build all rows. Each part records its own
decision in `docs/decisions.md`.

## Part 4 in short
The full intent, spec and plan are in `../2026-12-23-table-format/`.

- Format 2 stays the default. The merge is as quick on both formats, and the normal Athena engine cannot read format 3.
- The choice is on each object and model. The page warns that a table cannot go back from 3 to 2, and that people who
  use the normal Athena engine lose the table.
- It is worth it for a table that only Spark and Redshift read and that merges many times a day, because reads stay
  quicker between clean-ups.
- LUMEN has to support it too, so publishing a format 3 table waits for a LUMEN release that has it.

## Commits in part 2, in order
1. Failing tests for A3 to A11
2. Spec fields, reading the SQL (section 3), and finding the touched keys (`prism/core/changed_rows.py`)
3. Local engine, then Spark
4. The check, and publish refusal (A12 to A14)
5. Designer, Runs page and API (A16, A17); timings for A15 and for the limit on touched rows
6. The decision, `docs/changed-rows.md`, `docs/change-list.md`, `docs/master-workflows.md`, repo map
7. `make verify`, test record, pull request

## Dependencies
None.

## Asks to LUMEN, once this plan is approved
- `load_rebuild:changed` in the model runner, with the release that has it (after the change list in 0.9.0)
- The run record says how many rows were built and why, how many rows a full build corrected, and which ignored inputs
  changed, with an alert when rows were corrected
- Does the merge in LUMEN 0.3.0 write the changed keys into its condition? In our test this was 3.0 s, not 7.8 s
- A daily clean-up of tables that merge often, or a note that the Glue table optimiser must be on

## Done when
- `make verify` ends `RESULT: PASS` on each part's branch head, summary pasted in the pull request
- the reviewer agent has no open findings
- the verifier agent's test record has every acceptance line PASS, or NOT OBSERVED with the reason
