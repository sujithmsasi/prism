# Intent: the same standard columns in every table, and a choice of what reaches the datalake

- Date: 2026-12-22
- Owner: data engineer in a domain team
- Status: approved 2026-12-22
- Ticket: none

## Problem
The columns PRISM adds sit in different places in different tables, and nothing in the app lists them. A source with
many columns sends all of them to the datalake, although some have no use there.

## Outcome
Settings > Standards shows every column PRISM adds, what it means and where it is. The place is the same in every table,
for every source type. In the spec editor, a data engineer clears a box and that column stays in staging.

## Result checked on one real case
The synthetic customer file: `birth_date`, `email_count` and `phone_type` of the phone table stay in staging. The second
day loads, staging has all values, and new datalake rows are blank in those columns.

## Constraints
- Staging always has every column.
- No row of an existing table is lost or changed when names or places change.
- Both engines do the same.

## Not in this intent
- As a data engineer, I can remove old values of a left-out column from the datalake.
- As a platform owner, I can add my own standard columns.

## Open questions
- OQ1 Which LUMEN release reads the flag and the earlier names? -> LUMEN project. 0.4.0 is proposed.
