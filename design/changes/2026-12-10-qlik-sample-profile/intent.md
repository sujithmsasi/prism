# Intent: a CDC sample file shows its columns at the source details step

- Date: 2026-12-10
- Owner: data engineer in a domain team
- Status: approved 2026-12-10
- Ticket: none

## Problem
On New object for CDC (Qlik), choosing a Qlik change file showed only its file name and "Type the columns instead".
No columns appeared, the Object name stayed blank and Create draft was disabled without a reason, so the file looked
as if it had not parsed. The server log shows the upload succeeded and no profile request was made: the connector form
only profiled the sample when the draft was created. There was also no way to tell whether the same file had already
been loaded by another object.

## Outcome
Choosing the sample shows its profiled columns (Qlik header columns marked), fills the object name from the file
name without the `__ct` suffix and time stamp, warns when an object already loaded the same content, and says why
Create draft is disabled when it is.

## Result checked on one real case
`adyen_receive__ct_20261208T090000.csv` (synthetic Qlik change file: header__ columns, before-images with an empty
change mask) on finance_accounting/adyen: 8 rows and 16 columns shown, object name `adyen_receive`, and a warning that
names the object that loaded it earlier.

## Constraints
- D61, D108, D44 (content hash), thin-front-ends, tests-and-verify, company-free.

## Not in this intent
- Changing how drafts are made from a sample (unchanged since D108).

## Open questions
- none
