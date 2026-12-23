# Intent: choose Iceberg format 3 for a table, with a clear warning

- Date: 2026-12-23
- Owner: data platform lead
- Status: approved 2026-12-23
- Ticket: none

## Problem
PRISM writes every table in Iceberg format 2. Format 3 marks replaced rows in a quicker way, so a table that merges many
times a day stays quick to read between clean-ups. An engineer cannot choose it today. A wrong choice is also costly: a
table cannot go back to format 2, and some tools cannot read format 3 at all.

## Outcome
An engineer can choose format 3 for one object or one model, after PRISM has said what stops working. All other tables
stay in format 2.

## Result checked on one real case
The seeded `card_transaction` model, with Spark. The engineer picks **Format 3**, reads the warning, accepts it and
saves. The next run says that the table moved to format 3. The table has the same rows as before, and Query still reads
it. When the engineer picks format 2 again, PRISM says that the table stays in format 3, and why.

## What is known (2026-12-23)

**The gain is small.** One day of 48 merges of 500 rows each, on 1 crore rows, on one machine
(`../2026-12-23-rebuild-changed-rows/timings.md`):

| | Format 2 | Format 3 |
|---|---|---|
| Average merge | 1.9 s | 1.5 s |
| A query before the merges | 0.7 s | 0.7 s |
| The same query after the 48 merges | 1.1 s | 0.7 s |
| Clean-up | 33 s | 32 s |

**Who can use a format 3 table**

| Tool | Read | Write |
|---|---|---|
| Spark on Glue 5.1 or later, EMR 7.12 or later | yes | yes |
| Athena engine version 3, the normal one | **no** | **no** |
| Athena with the DuckDB engine, a preview since December 2026 | yes | yes, without MERGE |
| Redshift, patch 204 or later, on Serverless or RG nodes only | yes, without nested, binary or time columns | yes |
| PyIceberg 0.12, which PRISM uses for its local engine and to read Spark's tables | yes | **no** |

Sources: [AWS guidance on format 3](https://docs.aws.amazon.com/prescriptive-guidance/latest/apache-iceberg-on-aws/table-spec-v3.html),
[Athena with DuckDB](https://docs.aws.amazon.com/athena/latest/ug/duckdb-glue-catalog.html),
[Redshift](https://docs.aws.amazon.com/redshift/latest/dg/iceberg-v3-features.html). PyIceberg was tried here.

**Tried here with Spark 4.1.4 and Iceberg 1.11.0**
- A format 2 table moves to 3 with one `ALTER TABLE`, and no data file is written again. Earlier saves can still be read.
- Going back is refused. Replacing the whole table with a format 2 table is refused too: `Cannot downgrade v3 table to
  v2`. So a model set back to format 2 would fail on its next build of all rows, unless PRISM handles it.
- PyIceberg gave the right rows from a format 3 table after a merge. It cannot write one. So a load that runs on Lambda
  cannot write a format 3 table.

## Constraints
- Format 2 stays the default. A spec without the setting, its YAML and its digest stay the same
- engines-and-providers: the spec does not change between engines
- D192, D196 (models that build only the changed rows), D97 (Lambda and Glue split), D103 (Athena steps)

## Not in this intent
- As an engineer, I can move a table back to format 2 by building it again under a new name.
- As an engineer, I can use the new column types of format 3.
- As a platform owner, I can make format 3 the default for a domain.

## Open questions
- OQ1 Build this now, or when the Athena engine that reads format 3 is ready for production? -> answered: now
- OQ2 Which LUMEN release writes format 3? -> runtime (LUMEN) owner. It does not hold up the merge: publish stays refused
  until a release names it, and PRISM proposes 0.11.0
