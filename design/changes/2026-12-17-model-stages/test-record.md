# Test record: a big model runs as stages

- Branch head: `64a8b2e` (feature/prism-model-stages), 2026-12-17, Linux, Python 3.13, PySpark 4.1.4, Iceberg 1.11.0

## make verify
```
PRISM verify summary: commit 64a8b2e, Linux 6.18.44-fc-v2771, Python 3.13.18, Node v22.23.5
PASS          python tests                       1234 passed, 14 skipped [227s]
NOT OBSERVED  skipped python tests               14 skipped: 6 x could not import 'anthropic'; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [9s]
PASS          web tests                          326 passed [13s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file
PASS          scrub: home-folder paths, files that must not travel, notebooks with outputs, licence and copyright
RESULT: PASS (3 not observed)
```

## Acceptance
| # | Result | Evidence |
|---|---|---|
| S1 | PASS | `test_step_keep_and_hints_are_checked` (7 cases), `test_older_checkpoint_reads_as_a_work_table`, `test_keep_storage_and_hints_survive_save_and_reload` |
| S2 | PASS | `test_no_keep_is_one_stage_with_the_whole_model`, `test_a_kept_step_ends_a_stage_and_a_step_a_later_stage_reads_gets_its_own` |
| S3 | PASS | `test_compiled_stages_carry_sql_keep_storage_and_release`, `test_hints_are_written_as_spark_hints`, `test_a_broadcast_the_step_does_not_join_is_refused`, release tests, `without_ctes` tests |
| S4 | PASS | `test_a_step_read_twice_gets_a_cache_suggestion`, `test_a_join_of_three_tables_read_once_gets_a_persist_suggestion`, `test_preview_shows_keep_and_suggestions_per_step` |
| S5 | PASS | `test_import_carries_keep_and_hints_onto_steps` and three more import tests |
| S6 | PASS | Spark ran: `test_spark_runs_the_stages_with_the_same_rows_as_one_query` (cache, persist, checkpoint, table), `test_spark_applies_the_broadcast_hint`, `test_a_cached_stage_is_read_from_the_cache_by_later_stages` |
| S7 | PASS | Vitest `sets keep and broadcast from the step form and applies a speed tip` |
| S8 | PASS | Vitest `analyses a script, asks to map unknown tables, then creates the draft` (badges) |

## Not observed
- The editor in a running browser (Vitest renders it in jsdom only).
- LUMEN running the stages on Glue (LUMEN 0.3.0 is not built yet).
