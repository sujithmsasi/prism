# Plan: once a day, a person sees that the numbers are the same from the source to the mart

- Spec: `./spec.md`
- Branch: one `feature/prism-day-check-...` branch for each part, off `feature/prism-demo`
- Each part is one pull request

## Parts, in order

| Part | What a person gets | Acceptance lines |
|---|---|---|
| 1. Source to datalake | The page, the row count for every object, totals where named, the CLI and the export | A1 to A9, A13 to A15 |
| 2. Datalake to base, master and mart | Lines for models, with a proposal from PRISM, and the word Behind | A10 to A12 |
| 3. AWS | The block in the job configs, and the ask to LUMEN | A16 |

Part 1 is useful alone. The mistake in the seeded `merchant_activity` stays until part 2 can show it. Part 2 then corrects it,
with the check before and after.

## Commits in each part
1. Failing tests for its acceptance lines
2. Spec fields and `prism/core/day_check.py`
3. API, CLI and pages
4. The decision, `docs/day-check.md`, repo map
5. `make verify`, test record, pull request

## Dependencies
None.

## Asks to LUMEN, once this plan is approved
- A job that runs the `day_check` block after the last load of the day, and writes the results to its run record
- The first release that has it. It is after `table_format:3`, which is proposed for 0.11.0

## Done when
- `make verify` ends `RESULT: PASS` on each part's branch head, summary pasted in the pull request
- the reviewer agent has no open findings
- the verifier agent's test record has every acceptance line PASS, or NOT OBSERVED with the reason
