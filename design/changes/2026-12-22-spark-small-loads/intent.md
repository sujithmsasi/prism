# Intent: a small file loads quickly on Spark, and its log is easy to read

- Date: 2026-12-22
- Owner: product owner for PRISM
- Status: approved 2026-12-22
- Ticket: none

## Problem
The first Spark run of the customer sample (1.6 MB, 294 records, four tables) took 8 min 50 s on a Windows laptop with
12 cores. Its log has over 450 lines, nearly all of them Spark's own, so the few lines that say what PRISM did are hard to
find. One of them says "6 left out by the spec" and not why.

## Outcome
A small file loads on Spark in well under a minute after Spark has started. The run log shows PRISM's steps, says why
records are left out, and keeps Spark's own lines one click away.

## Result checked on one real case
The customer sample on the Spark engine, set to work as on Windows: before and after, with the same tables.

## Constraints
- engines-and-providers (the spec and the results stay the same on both engines), datalake-scd2, plain-language,
  thin-front-ends, tests-and-verify, decisions-log, company-free.
- No new dependency. The code still works on Spark 3.5.

## Not in this intent
- Loading several tables at the same time.
- The jobs that run on AWS.

## Open questions
- none
