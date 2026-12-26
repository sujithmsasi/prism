# Intent: load very large JSON files cheaply

- Date: 2026-12-22
- Owner: data engineer in a domain team
- Status: draft
- Ticket: none

## Problem
A customer master (MDM) export is one very large JSON file with nested lists. Spark could not process it, or the job
cost too much to run every day. PRISM reads CSV files, database tables and change files, but no JSON.

## Outcome
A JSON export of any size loads into a customer table and one table per nested list, and a normal day costs only what
changed.

## Result checked on one real case
The seeded object `customer_mdm.customer`. Run "Day 1: full export", then "Day 2: small changes". Day 2 reads 302
records and loads 15. The address that was removed is closed. The new attribute is shown for review. "Large file" loads
200 MB as parts. A 4 GB file splits with `json-split` in under 200 MB of memory.

## Constraints
- datalake-scd2 (D56, D58), engines-and-providers (D64), specs from the UI (D10), synthetic data only
- No new dependency; the splitter must run on a Lambda and on a Windows laptop

## Not in this intent
- As a domain team, I can run the JSON job in AWS, so that it loads every night (needs a LUMEN release)
- As a data engineer, I can get a table for a list inside a list

## Open questions
- OQ1 size, layout, number of files, daily change and deletes of the real export -> owner of the MDM feed
- OQ2 which nested lists are used downstream -> data engineer in the domain team
