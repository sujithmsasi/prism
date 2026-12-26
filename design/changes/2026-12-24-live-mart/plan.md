# Plan: a few important numbers in a mart are only minutes old, and they agree with the full mart at the end of the day

- Spec: `./spec.md` (approved 2026-12-24)
- Branch: one `feature/prism-live-...` branch for each part, off `feature/prism-demo`
- Each part is one pull request

## Parts, in order

| Part | What a person gets | Acceptance lines |
|---|---|---|
| 1. A mart that reads a model live | Make a live mart, the run after each load, the page and the end of day check. No wait for base and master | A1 to A10 |
| 2. Rows that wait in staging | Load to staging only, and live numbers before the datalake has the rows | A11 to A16 |
| 3. AWS | The job config, and the ask to LUMEN | A17 |

Part 1 is useful alone, and it is the larger gain: two or three runs less between a load and the numbers. Part 2 is for large
tables whose datalake loads less often.

## Commits in each part
1. Failing tests for its acceptance lines
2. Spec fields and core
3. API, CLI and pages
4. The decision, `docs/live-mart.md`, repo map
5. `make verify`, test record, pull request

## Dependencies
None.

## Asks to LUMEN, once this plan is approved
- Which release can have `input_read:live`? 0.13.0 is proposed
- Can the staging step start a live mart when it ends, one run at a time?
- Can the datalake step of a split job have its own clock?
- The clean-up of old saves for a table that is saved every few minutes

## Done when
- `make verify` ends `RESULT: PASS` on each part's branch head, summary pasted in the pull request
- the reviewer agent has no open findings
- the verifier agent's test record has every acceptance line PASS, or NOT OBSERVED with the reason
