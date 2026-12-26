# Intent: times in a file are right, and the next file is found

- Date: 2026-12-25
- Owner: data engineer who onboards payment report files
- Status: approved 2026-12-25

## Problem
Files shaped like the public Adyen report documents load with wrong times, or do not load.
A new object ignores the file's time zone column, so 13:00 CET is stored as 13:00 UTC, and nothing says so.
Codes such as `CEST` and `PDT` stop the load. The suggested file name pattern can miss the file of the next day.

## Outcome
A payment report with local times loads with the right UTC times, and its next file loads with the same spec.

## Result checked on one real case
A synthetic payments accounting file with a `TimeZone` column, uploaded in the onboarding form.
The draft reads `booking_date` with the time zone in `time_zone`. 13:00 CET is stored as 12:00 UTC.

## Constraints
- data-standards (UTC timestamps), specs-from-the-ui (every spec field is in the form), plain-language (D142)
- No new spec field, so a job in AWS needs no newer LUMEN release for it

## Not in this intent
- As a data engineer, I can give a fixed time zone to a file that has no time zone column.
- As a data engineer, I can correct the times of rows that are already loaded.
- As a data engineer, I can load a report whose reserved columns are not in the spec without a review.
