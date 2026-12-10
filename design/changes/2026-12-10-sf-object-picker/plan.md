# Plan: Salesforce object combobox

- Spec: `./spec.md` (approved 2026-12-10)
- Branch: `feature/prism-sf-object-picker` off `feature/prism-demo`

## Commits, in order
1. Intent, spec, plan and decision D127
2. Tests for A1 to A7 (`web/src/components/sfObjectCombobox.test.tsx`)
3. `SfObjectCombobox` and its use on New object
4. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- reviewer agent has no open findings
- the test record has every acceptance line PASS, or NOT OBSERVED with the reason
