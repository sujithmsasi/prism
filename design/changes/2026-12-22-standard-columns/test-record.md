# Test record: all 10 acceptance lines pass

- Spec: `./spec.md`
- Commit: fb5563c on `feature/prism-datalake-columns`
- Where: Linux (Ubuntu 24.04), Python 3.13.18, Node v22.24.0; local engine and Spark (PySpark 4.1.4)
- Recorded by: the author of the change, 2026-12-22. The verifier agent did not run

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Run as `python scripts/verify.py`, with PySpark and Java, so the Spark tests ran too.
```
PRISM verify summary: commit fb5563c, Linux 6.18.44-fc-v4990, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       1812 passed, 13 skipped, 1 warning [522s]
NOT OBSERVED  skipped python tests               13 skipped: 6 x could not import 'anthropic'; 4 x cfn-lint is not installed; 3 x could not import 'boto3'
PASS          AI evals (stand-in AI)             10 golden cases, score 1.00 [2s]
PASS          web build (type check + bundle)     [14s]
PASS          web tests                          418 passed [23s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed: https://github.com/gitleaks/gitleaks
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file (or only blank lines): add your personal details, one per line
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
------------------------------------------------------------------------
RESULT: PASS (3 not observed)
```

## Acceptance lines
The app ran on a throwaway root with synthetic data, walked in Chromium. Screenshots are kept outside the repo. The walk
was on an earlier commit. After the review fixes, A5 was repeated through the API and a load from the command line.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | Settings > Standards lists 16 columns with meaning, type and layers, in table order. `1-standards-page.png` |
| A2 | PASS | `test_every_seeded_object_and_child_table_has_the_same_standard_columns_in_the_same_places` |
| A3 | PASS | "2 of 10 columns stay in staging only", "1 of 3 columns stays in staging only" for the phone table, a Breaking change note; the key box is locked. `2-datalake-boxes.png` |
| A4 | PASS | Version 2 published, day 2 loaded: 114 changed. Staging has `phone_type` in the 50 rows shown. The old datalake versions have it. `test_leaving_out_a_column_later_keeps_its_old_values_and_blanks_new_ones` checks the blanks in new versions |
| A5 | PASS | Two names changed on the page (`3-change-a-name.png`). The Data tab showed them at once. After the next load the phone table had 332 rows (330 before, 2 new versions). Changed back, and changed once more, with the same result |
| A6 | PASS | `test_a_change_only_in_a_left_out_column_adds_no_version`; on both engines in `test_spark_engine.py` |
| A7 | PASS | `test_a_name_that_cannot_work_is_refused` and the five tests on names in use now or before |
| A8 | PASS | `test_an_older_spark_table_gets_the_standard_order_and_new_names`, `test_append_tables_and_layouts_are_identical`, `test_spark_renames_a_load_column_before_a_source_column_takes_its_old_name` |
| A9 | PASS | `test_run_groups.py`: a group, an object whose group is on an older release, new names, and jobs that change together |
| A10 | PASS | `test_models_do_not_see_a_left_out_column`, `test_a_model_does_not_get_old_values_of_a_left_out_column` |

## Also seen
- A reviewer agent read the diff and found five cases where new names could mix up two columns, tables or jobs. Each has
  a failing test in one commit and the fix in the next.

## Not observed, and who checks it
- Nothing ran on AWS. No LUMEN release has these settings yet -> LUMEN project, with its release.
- Four template checks need cfn-lint, and nine tests need the AI or AWS packages -> a laptop with the extras.
- The two scrub checks for secrets and personal patterns -> before the code is copied out of this repo.
