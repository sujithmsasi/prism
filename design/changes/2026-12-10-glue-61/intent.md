# Intent: new domain repository links generate AWS Glue 6.1 jobs on Graviton workers

- Date: 2026-12-10
- Owner: data engineer in a domain team
- Status: approved 2026-12-10
- Ticket: none

## Problem
Every Glue job PRISM generates runs on Glue 5.1 (Spark 3.5.6, Python 3.11, Iceberg 1.10) on x86 `G.1X` workers.
PRISM's own Spark engine runs Spark 4.1 and Iceberg 1.11, so LUMEN has to keep its Spark code working on two Spark
major versions. AWS Glue 6.1 (generally available 2026-11-29) runs Spark 4.1.3, Python 3.14 and Iceberg 1.11.0, and
its Graviton (arm64) workers cost about 10% less per DPU-hour than x86 workers of the same size.

## Outcome
A repository link added in New domain or Edit domain defaults to Glue 6.1, and its Glue jobs (objects, the split
datalake job, run groups, models) use Graviton worker types. A link can choose x86 workers for a job whose libraries
have no arm64 build. Links that already exist keep the Glue version they were saved with.

## Result checked on one real case
Publishing the seeded Adyen settlement object through a new link: the CloudFormation template says
`GlueVersion: "6.1"` and `WorkerType: G.1X.GRAVITON`, the job config's resources say the same, and the publish
preview says which LUMEN release runs on Glue 6.

## Constraints
- D86, D87, D96, D99; deploy-through-iris (PRISM writes templates, never deploys); tests-and-verify; company-free.
- Workers stay fixed size (`WorkerType` and `NumberOfWorkers` both set), so Glue 6.1's managed scaling never starts.

## Not in this intent
- Moving existing links to 6.1 (a person changes the Glue version on the link).
- Reading Glue Data Catalog lineage or system tables.
- The LUMEN capability manifest (D90), which is not built: the supported Glue versions come from a constant until it is.

## Open questions
- none
