# Plan: a big model runs as stages, with keep and Spark hints per step

- Spec: `./spec.md` (approved 2026-12-17)
- Branch: `feature/prism-model-stages` off `feature/prism-model-compiled-sql` (PR 108, D155), into `feature/prism-demo`

## Commits, in order
1. Intent, spec, plan and decision D156
2. Step fields, stage cutting, compiled `stages`, hints, stage SQL without WITH, Spark `run_stages`, suggestions,
   with tests S1 to S4 and S6
3. Import existing job: script calls and SQL hints onto steps, with tests S5 and S8
4. Step editor speed options and tips, with test S7
5. Docs (`domain-repo-publish.md`, `master-workflows.md`), repo map
6. Review fixes; `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- reviewer agent has no open findings
- test record has every acceptance line PASS, or NOT OBSERVED with the reason
