# Spec: a big model runs as stages, with keep and Spark hints per step

- Intent: `./intent.md` (approved 2026-12-17)
- Status: approved 2026-12-17
- Decisions: D156 (relies on D94, D115, D116, D155)

## Design
- `prism/core/model_spec.py`: `_Step.keep`, `storage`, `hints` (`StepHints`, `Repartition`), `kept()` (reads the
  older `checkpoint: true` as `table`), with checks.
- `prism/core/model_steps.py`: `step_reads`, `stage_groups` (where stages end), `keep_suggestions`.
- `prism/core/modelling.py`: `spark_stages` (per-stage SQL, keep, storage, release), `with_hints` (Spark SQL hints
  through sqlglot), `without_ctes` (stage SQL as nested subqueries), `compiled.stages`; Spark `_build` runs stages;
  the step preview carries `keep` and `suggestions`.
- `prism/engine/spark_iceberg.py`: `run_stages` (cache, persist, localCheckpoint, work table; release; clean up).
- `prism/core/legacy_import.py`: `_speed_calls`, `_sql_hints`, `_apply_speed`; `CACHE TABLE`.
- `web/src/pages/ModelSteps.tsx` (Speed options, Speed tip), `ImportJobPage.tsx` (badges), `modelEdit.ts` helpers.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| S1 | test (python) | bad keep and hint combinations | validate | each refused with a plain reason; `checkpoint: true` reads as `table` |
| S2 | test (python) | no keep; one kept step | cut | one stage; a kept step and any step a later stage reads end stages |
| S3 | test (python) | the seeded model with keeps and hints | compile | `stages` with names, steps, keep, storage, release, marked params, no WITH; hints as Spark hints under the alias; a bad broadcast refused |
| S4 | test (python) | a step read twice; a three-table join read once | preview | cache and persist suggestions, gone once kept |
| S5 | test (python) | a script with cache, persist, cacheTable, CACHE TABLE, repartition, coalesce, localCheckpoint, broadcast, SQL hints | import | each on its step, listed as replaced; SHUFFLE_HASH and an unplaced broadcast asked |
| S6 | test (python, Spark) | each keep kind | run on Spark | same rows as the local one-query build; three stages; broadcast in the plan; a cached stage read from the cache |
| S7 | test (Vitest) | the step editor | set keep, storage, broadcast; click a Speed tip | the spec carries them; the list shows the keep badge |
| S8 | test (Vitest) | an import result with keep and hints | show | badges on the step |
