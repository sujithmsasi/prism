# Intent: a clean Salesforce object picker on New object

- Date: 2026-12-10
- Owner: data engineer in a domain team
- Status: approved 2026-12-10
- Ticket: none

## Problem
New object for a Salesforce API used the browser's datalist for the object. It opened narrower than the field and
offset from it, in the browser's light style on the dark theme, with two lines per object, so a 1,460-object org looked
cluttered and gave no sign of which objects were already in PRISM.

## Outcome
A combobox under the field at its full width, one compact row per object with its label, kind and status, the search
highlighted, and keyboard navigation.

## Result checked on one real case
The demo org on the crm system: typing "acc" lists Account (In PRISM), AccountHistory and AccountShare with the match
marked; "opp" and Enter picks Opportunity and names the object opportunity.

## Constraints
- D124; tests-and-verify; company-free; UI only.

## Not in this intent
- Replacing the other datalists (AWS profiles and regions in Settings).

## Open questions
- none
