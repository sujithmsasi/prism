# Spec: pin sqlglot and keep the compiled Spark SQL in files

- Intent: `./intent.md` (approved 2026-12-18)
- Status: approved 2026-12-18
- Decisions: D161

## Design
- `pyproject.toml`: `sqlglot~=30.41.0` (any 30.41.x, nothing newer).
- `tests/test_sqlglot_pin.py`: the pin is `~=X.Y.Z` and the installed release matches it; for every model under
  `specs/*/models/`, the `compiled` block PRISM publishes (D155) and the readable SQL (`format_sql`) equal the
  files in `tests/golden/sqlglot/`; ten DuckDB constructs (outer joins, QUALIFY, casts, dates, strings, FILTER,
  ANTI JOIN, named parameters) turn into the same Spark SQL.
- `PRISM_UPDATE_GOLDEN=1` rewrites the files; the diff is reviewed and explained in the decision that moves the pin.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | pyproject.toml | read the sqlglot line | it is `~=X.Y.Z` and the installed release is X.Y |
| A2 | test | each seeded model | publish bundle built | its `compiled` block equals the stored file |
| A3 | test | each seeded model | formatted | the readable SQL equals the stored file |
| A4 | test | the DuckDB cases | `spark_sql` | the Spark SQL equals the stored file |
| A5 | test | an older sqlglot installed | run the tests | they fail and name the model or case that changed |

## Tests to write first
- `tests/test_sqlglot_pin.py` (A1-A4); A5 is a manual run with sqlglot 25.34.0, recorded in the test record.

## Standards check
- decisions-log (D161), tests-and-verify, engines-and-providers (the spec does not change), company-free.

## Risks and rollback
- A laptop with an older sqlglot fails A1 until `pip install -e .` is run again; the message says so.
- Rollback: revert the D161 commits; no data or API change.
