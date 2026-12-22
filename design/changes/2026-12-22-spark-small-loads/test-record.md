# Test record: a small file loads quickly on Spark, and its log is easy to read (D184)

- Spec: `./spec.md`
- Commit: 8fc62d2 on `feature/prism-spark-small-loads`
- Where: Linux, Python 3.13, Node 22; local engine and Spark 4.1.4
- Data: synthetic only, the customer master sample

## make verify
```
PRISM verify summary: commit 8fc62d2, Linux 6.18.44-fc-v4990, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       1851 passed, 1 skipped [698s]
NOT OBSERVED  skipped python tests               1 skipped: 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             10 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [18s]
PASS          web tests                          417 passed [27s]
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

The Spark tests are not part of the Python line above. `pytest -m spark` on commit 86f73b4: 37 passed. Only a web test
changed after that commit.

## Acceptance lines
| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `test_a_small_load_starts_no_python_programs_and_writes_one_file_a_table` |
| A2 | PASS | `test_a_small_load_asks_spark_few_questions` |
| A3 | PASS | `test_repeated_and_unchanged_rows_are_counted_as_on_the_local_engine`, `test_changes_sent_again_in_another_file_change_nothing`, `test_json_object_and_child_tables_match_the_local_engine` |
| A4 | PASS | `test_a_large_frame_keeps_its_partitions`. Spark 3.5 is only imitated here, by its version number |
| A5 | PASS | `tests/test_json_source.py`, `tests/test_json_first_load.py` |
| A6 | PASS | `web/src/components/runlog.test.tsx` |
| A7 | PASS | Set to 12 tasks and new Python programs, as on Windows: 99 to 21 seconds for the first file, 121 to 14 for the second. Linux's own settings: 31 to 22, and 19 to 15. Written in D184 |
| A8 | PASS | In the running app: Run now on Spark. The log shows PRISM's lines, the box for the Spark lines, and "6 with entityTypes/Organisation" left out |

## Also seen
- A code review before the pull request found two problems. The reason for left-out records was lost when a first load
  carried on after a stop, and the lines under a Spark error were folded away. Both are corrected, with tests.
- The first full check failed on one web test for the Models page. It looked for a Spark line that is now folded away.
  The test now ticks the box first.

## Not observed, and who checks it
- The time on a real Windows laptop -> the person who runs PRISM there, on the next Spark run
- Spark 3.5 on Glue 5.1 -> LUMEN, when it uses this path
