# Intent: Import an existing job straight from AWS Glue or a linked repository

- Date: 2026-12-09
- Owner: data engineer in a domain team
- Status: approved 2026-12-09 (builds on D116)
- Ticket: none

## Problem
Import existing job (D116) takes a pasted or uploaded script. The script that actually runs lives in a Glue job
(its S3 script location) or in the domain's repository, so a person first has to find and download it, and the
job's default arguments, which carry environment values, are lost on the way. A long Glue master job also showed
five patterns the importer got wrong: f-string table names, temp views of derived DataFrames, anti-joins against
the target, `CREATE TABLE` for the target and audit table, and header comments raised as questions.

## Outcome
On the Import page, a person chooses "From AWS Glue" (profile, region, job) or "From domain repository" (linked
repository, file), PRISM reads the script read-only, shows where it came from and the job's arguments, and the
analysis turns that script into steps, declarations and questions without the five mistakes.

## Result checked on one real case
The anonymised customer profile master job (`tests/fixtures/legacy/customer_profile_master_job.py`) imports as
three steps over its seven source tables, with session setup, table-exists checks, the anti-join, the merge or
create, the processed flag and the audit table replaced by declarations.

## Constraints
- Read only on AWS and GitHub; boto3 as an optional extra; AWS error text never shown (it can hold account ids).
- Only repositories linked on the domain.

## Not in this intent
- As a domain engineer, I import a Glue Studio visual job from its graph.
- As a domain engineer, I import a job whose code is spread over a zip of modules.
