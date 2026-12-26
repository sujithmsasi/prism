# Plan: a model with joins and totals is built on the Visual tab alone

- Spec: `./spec.md` (approved 2026-12-26)
- Branches: one for each part, each off the one before it, all into `feature/prism-demo`

## Parts, in order
Each part is one pull request with its failing tests first, its decision, `make verify` and a reviewer pass.

1. `feature/prism-visual-totals` (D223): totals for each group. Design files of all parts.
2. `feature/prism-visual-column-ticks` (D224): tick list to choose columns.
3. `feature/prism-visual-join-conditions` (D225): a join with a fixed value or a range.
4. `feature/prism-visual-flow` (D226): join columns in the flow picture, full names, boxes that move, a join by
   drawing a line.
5. `feature/prism-visual-formula-box` (D227): a large box for a worked-out column.
6. `feature/prism-visual-small-fixes` (D228): short names, the "no match" note, the first step, a new short name in SQL
   and steps.

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the head of each branch, summary pasted in the pull request
- the reviewer agent has no open findings
- the test record has every acceptance line PASS, or NOT OBSERVED with the reason
