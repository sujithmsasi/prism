# Intent: record counts a person can trust after a Salesforce import

- Date: 2026-12-10
- Owner: data engineer in a domain team
- Status: approved 2026-12-10
- Ticket: none

## Problem
A picklist object imported from a real org said "about 1,559 records at import", but a full Bulk API pull loaded 4 rows. Nothing showed
which number was right: the import count came from `/limits/recordCount`, a cached snapshot, and the local pull never compared what it read
with the job's own record count.

## Outcome
The import states the object's exact count, and a pull that reads fewer records than its Bulk job reports fails instead of loading part of them.

## Result checked on one real case
The demo org (cached count 12,840, 25 live records): the import says 25 records and the pull loads 25; a read cut to one page fails with
"read 10 of 25 records" and lands nothing.

## Constraints
- D110, D120; tests-and-verify (failing test first); company-free.

## Not in this intent
- Exact counts on the objects list (one COUNT() per object would be hundreds of calls).

## Open questions
- none
