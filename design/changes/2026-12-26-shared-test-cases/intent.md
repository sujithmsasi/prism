# Intent: one set of test cases that PRISM and the AWS jobs both pass

- Date: 2026-12-26
- Owner: data engineer in a domain team
- Status: approved 2026-12-26
- Ticket: none

## Problem
"How to apply a change file" is written in PRISM's two engines and again in the AWS runtime (LUMEN), and nothing
checks that they give the same answer. In the owner's words: "tested in prism is not a proof that it will work in
aws and give same result". A test on 2026-12-26 ran the same files through all of them: eight kinds of load gave the
same rows, and four gave different rows while every run said it had succeeded.

## Outcome
One folder in this repository holds test cases with known answers, and `make verify` shows that both PRISM engines
give those answers, so any other runtime can prove the same with the same files.

## Result checked on one real case
The case `qlik_update_and_delete_in_one_file`: a change file with an update of payment 1 and its delete. The folder
has the spec, the two files and the rows that must be in the datalake and in base after each file. `make verify`
loads them on the local engine and, where Spark is installed, on the Spark engine, and fails when one row differs.
After the second file base has no row of payment 1.

## Constraints
- engines-and-providers: the spec is the same on every engine; a behaviour is tested on local and on Spark.
- deploy-through-iris: PRISM never calls LUMEN and builds no LUMEN feature. The cases are plain files that LUMEN's
  own tests can read.
- company-free and synthetic data only: every file comes from `data/synthetic/`.
- tests-and-verify: the answers are written by a command and reviewed as a diff, never typed by hand.
- No new dependency.

## Not in this intent
- As a release owner, I see at publish when the pinned LUMEN release has not passed the cases an object needs
  (next slice, `2026-12-26-cases-at-publish`).
- As a data engineer, I have shared cases for models (base, master and mart).
- As a data engineer, I have shared cases for files in an older layout (D106), JSON files, REST API and JDBC.
- As a data engineer, I have shared cases for AWS DMS files in Parquet.
- LUMEN's own tests read the folder (LUMEN's repository; the ask is in the shared PRISM and LUMEN document).

## Open questions
- OQ1 Should the 1:1 base table also be compared on `created_ts` and `updated_ts`? -> platform owner, after LUMEN's
  first run of the cases.
