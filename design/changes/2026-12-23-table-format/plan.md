# Plan: choose Iceberg format 3 for a table, with a clear warning

- Spec: `./spec.md` (approved 2026-12-23)
- Branch: `feature/prism-table-format` off `feature/prism-demo`

## Commits, in order
1. Failing tests for A1 and A3 to A10
2. The two spec fields, and the engines
3. Publish: the capability, Lambda, the split and Athena steps
4. The choice and the warning in the web app (A2), and the line in the pull request
5. The decision, `docs/table-format.md`, `docs/domain-repo-publish.md`, repo map
6. `make verify`, test record, pull request

## Dependencies
None.

## When to build
It is built now, so that the choice is ready for the first table that only Spark or Redshift reads. Format 2 stays the
advice for all others, until the Athena engine that reads format 3 is ready for production:
- the gain today is 0.4 s on a query and 0.4 s on a merge, for a table of 1 crore rows
- a table in format 3 is lost to everyone on the normal Athena engine, and cannot go back
- LUMEN has to build it too, so nothing can be published in format 3 before that
- waiting costs nothing for a table: it can move from 2 to 3 on any later day, without writing its data again

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the pull request
- the reviewer agent has no open findings
- the verifier agent's test record has every acceptance line PASS, or NOT OBSERVED with the reason
