# Plan: pin sqlglot and keep the compiled Spark SQL in files

- Spec: `./spec.md` (approved 2026-12-18)
- Branch: `feature/prism-sqlglot-pin` off `feature/prism-demo`

## Commits, in order
1. Intent, spec, plan; golden tests and files for the compiled Spark SQL
2. Pin sqlglot; D161
3. Test record, `make verify`, pull request

## Done when
- `make verify` ends `RESULT: PASS`; A5 seen with an older sqlglot
