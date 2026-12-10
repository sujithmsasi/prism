# Spec: Salesforce object combobox

- Intent: `./intent.md` (approved 2026-12-10)
- Status: approved 2026-12-10
- Decisions: D127 (relies on D124)

## Design
- Spec fields, core, API and CLI: none.
- UI: `web/src/components/SfObjectCombobox.tsx` (`SfObjectCombobox`, `rankSfObjects`, `Highlight`, `SF_PICKER_LIMIT`);
  `pages/OnboardWizard.tsx` `SalesforceObjectPick` uses it instead of `<datalist>`. The wizard's own checks (not in the
  org, already in PRISM) and the hint under the field are unchanged.
- Engines: unchanged.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (web) | objects with history and label-only matches | rank "account", "customer" | exact, prefix, contains, label; main before history |
| A2 | test (web) | 1,460 objects | rank | 100 shown, total 1,460 |
| A3 | test (web) | the picker | type "acc" | popup as wide as the input; badges CDC, In PRISM, history; match marked; "4 matches" |
| A4 | test (web) | A3 | arrows, Enter, Escape, ArrowDown again | moves and wraps; picks; closes; reopens with every object |
| A5 | test (web) | a later row active | narrow the search, Enter | first match picked |
| A6 | test (web) | the picker | click a row, Clear, no match, click outside | picks; clears; "No object matches"; closes |
| A7 | test (web) | objects not fetched | focus | disabled, no list |
| A8 | ui | demo org, crm, dark and light themes | open, search, pick | as in the intent |

## Tests to write first
- `web/src/components/sfObjectCombobox.test.tsx`; existing `web/src/pages/sourceTypes.test.tsx` still drives the field by label.

## Standards check
- thin-front-ends: UI only. tests-and-verify: Vitest per line, make verify. decisions-log: D127. company-free: synthetic names.

## Risks and rollback
- Screen readers: role combobox with aria-activedescendant and a listbox; the hint is linked with aria-describedby.
