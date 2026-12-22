# Intent: each datalake load writes down which rows and which columns changed

- Date: 2026-12-22
- Owner: data platform lead
- Status: approved 2026-12-22
- Ticket: none

## Problem
A load into the datalake touches a few rows, but nothing after it knows which ones. A model reads every current row
again, so a 30-minute refresh costs as much as a daily one. D94 planned to read the changed rows with Iceberg's
incremental read. That read returns nothing after a MERGE, with no error, and Iceberg's changelog view does not work
on merge-on-read tables.

## Outcome
A person can switch on a change list for an object. From then on each load writes one small row for each key it
touched, with the columns that changed, and the object page shows it for each load.

## Result checked on one real case
The seeded `payment_in_transit` (change files). With the change list on, the second file lists its new, changed and
deleted payments, and for a changed payment only the columns with another value.

## Constraints
- datalake-scd2, data-standards, engines-and-providers (both engines write the same list), specs-from-the-ui
- D58 to D60 (history), D94 (`read: changes`), D178 and D179 (child tables), D182 (standard columns), D184 (few steps
  for a small load on Spark)
- An object with the change list off loads as before, and its YAML and digest stay the same

## Not in this intent
- As an engineer, I can have a model build only the touched keys again, so that a fast speed is also cheap (next).
- As a platform owner, I can delete old change list rows after some days, so that the list stays small.
- As an engineer, I can keep a change list for a model's own table, so that a mart can follow its master.

## Open questions
- OQ1 Which LUMEN release writes the list? -> LUMEN. Publishing an object that uses it waits for the answer.
