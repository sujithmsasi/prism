# Iceberg table format 2 or 3

Every PRISM table is an Iceberg table in **format 2**. One object or one model can ask for **format 3** (D197).

```yaml
datalake:            # an object: the datalake table, its child tables and the 1:1 base table
  history: scd2
  table_format: 3
```
```yaml
load:                # a model: its table
  pattern: merge
  table_format: 3
```

## When it is worth it
Only for a table that merges many times a day. After 48 merges of 500 rows on a table of 1 crore rows, a query took 0.7 s in
format 3 and 1.1 s in format 2. A merge took 1.5 s and 1.9 s. After a clean-up, both are the same.

So PRISM refuses format 3 where nothing is merged: an object with `history: append`, and a model with another pattern than
`merge`. Staging tables and change lists only get new rows, so they always stay in format 2.

## What stops working
- **A table cannot go back.** The move from 2 to 3 writes no data file again. There is no way from 3 to 2.
- **The normal Athena engine (version 3) cannot read the table.** The Athena engine with DuckDB can. It was a preview in
  December 2026, and it has no MERGE.
- **A load that runs on Lambda cannot write it**, because PyIceberg writes only format 2.
- **Redshift** reads it on patch 204 or later, on Serverless or RG nodes. It cannot read nested, binary or time columns there.
- Spark reads and writes it on Glue 5.1 and EMR 7.12, or later.

Sources: [AWS guidance](https://docs.aws.amazon.com/prescriptive-guidance/latest/apache-iceberg-on-aws/table-spec-v3.html),
[Athena with DuckDB](https://docs.aws.amazon.com/athena/latest/ug/duckdb-glue-catalog.html),
[Redshift](https://docs.aws.amazon.com/redshift/latest/dg/iceberg-v3-features.html), read on 2026-12-23.

## What a run does
- **Spark, new table:** it is made in the format of the spec.
- **Spark, table in format 2, spec says 3:** the run moves the table just before it writes, and says so.
- **Spark, table in format 3, spec says 2:** the table stays in 3, and the run gives a warning. This also holds when the
  whole table is written again, because Iceberg refuses to replace a format 3 table with a format 2 one. To get format 2
  back, delete the table and load it again. Models that read it then build all rows once.
- **Local engine:** it writes format 2, with the same rows, and says so.

The move changes no row. So the check of a model that builds only the changed rows still holds, and its next run still
builds only those.

## Publishing
Publish is refused, with the reason, when:
- the job's LUMEN release does not name `table_format:3`. The first one is planned as 0.11.0, a proposal.
  `runtime.table_format_since` in `config.yaml` overrides it
- the job loads the datalake on Lambda only. This also counts for a member's own job, when its run group is published
- the job runs on Glue older than 5.1
- a published model of the same domain reads the table in an Athena step

When a Lambda loads staging and Glue loads the datalake, the datalake step always runs on Glue: the limits in `on_lambda_when`
are 0.

These rules hold for good once a version with format 3 was published in PRISM, also when a later version says 2: the table
in AWS may have moved since. To load on Lambda again, use a new object or model name.

The pull request carries the warning. For an object, the approver also has to confirm the change, as for any
change that cannot be undone.

PRISM cannot see who reads a table outside PRISM. That is why the page asks the person to ask them first.
