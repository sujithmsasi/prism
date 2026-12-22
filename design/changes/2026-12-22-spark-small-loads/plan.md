# Plan: a small file loads quickly on Spark, and its log is easy to read

- Spec: `./spec.md` (approved 2026-12-22)
- Branch: `feature/prism-spark-small-loads` off `feature/prism-demo`

## Commits, in order
1. Failing tests for Python programs, files and the log
2. Rows go to Spark through Arrow
3. The reason for left-out records; Spark lines folded away
4. Failing test for the number of stages, then fewer queries
5. D184, docs, test record

## Done when
- `make verify` ends `RESULT: PASS`, the Spark tests pass, and the times before and after are written down
