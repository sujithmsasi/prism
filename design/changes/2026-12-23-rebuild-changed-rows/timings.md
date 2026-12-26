# Timings: merge and rebuild on a large table

Measured on 2026-12-23 with Spark 4.1.4 and Iceberg 1.11.0 on one machine with 4 cores and a local disk. The table
has 1 crore (10 million) rows and 25 columns, and is about 1 GB in 16 files.
The data is synthetic. Each number is one run, so read small differences as equal. On S3 every file read and
write costs more time, so the times in AWS will differ. The order between the ways should stay the same.

## One merge of 500 rows (450 changed, 50 new)

| Table and merge | Time | Written |
|---|---|---|
| Copy-on-write: rewrites each file that has a changed row | 41.5 s | 1,100 MB |
| Merge-on-read, format 2 (PRISM's standard today) | 7.8 s | 0.1 MB |
| Merge-on-read, format 3 | 7.9 s | 0.1 MB |
| Format 2, 16 buckets on the key | 7.5 s | 0.2 MB, in 16 files |
| Format 2, sorted by the key hash | 5.3 s | 0.1 MB |
| Format 2, not sorted, with the 500 keys written into the merge condition | 3.0 s | 0.1 MB |
| Format 2, sorted, with the 500 keys written into the merge condition | 2.1 s | 0.1 MB |
| Format 2, the 500 newest ids, with the lowest and highest id in the merge condition | 0.8 s | 0.1 MB |

What this says:
- **Merge-on-read is the right write method** for small, frequent loads. PRISM's tables already have it.
- **Writing the keys into the merge condition helps most**, and needs no change to the table.
- **A bucket key does not help.** 500 keys fall in all 16 buckets, so no bucket is skipped, and each merge writes 16
  small files.
- **Sorting by the key hash helps a little.** The hash is random, so the changed keys are in every file.
- **An id that grows with time helps a lot** when mostly new ids change, because Spark then reads only the newest file.

## Part 1: a whole model run in PRISM

A model that copies its input, with `pattern: merge`, 21 columns, in PRISM on the same machine. All rows are still
read and worked out; only the writing changed.

| Rows in the table | Changed | Before part 1 | After part 1 |
|---|---|---|---|
| 10 lakh | first run | 47 s | 15 s |
| 10 lakh | 451 | 61 s | 14 s |
| 10 lakh | none | 59 s | 8 s |
| 1 crore | 451 | not measured | 59 s, of which the merge is 3 s |
| 1 crore | 5,000 | not measured | 69 s, of which the merge is 7 s |

Most of the time left is working out and comparing all rows,
which part 2 avoids.

## Part 2: only the changed rows, a whole model run in PRISM

`card_transaction` joins transactions and cards. Its twin is the same model and builds all rows. For each round,
transactions and cards changed (four transactions to each card in a round of 500), and both models ran on the same
inputs. After every round both tables had the same rows. Same machine and versions; Spark was already started, except
where the table says so.

| Rows in the table | Changes | Only the changed rows | All rows |
|---|---|---|---|
| 10 lakh | 500 | 7.5 s | 14.1 s |
| 10 lakh | 50,000 (5% of the rows) | 14.9 s (just after Spark started) | 18.3 s |
| 10 lakh | 1,25,000 (about 12%) | 23.5 s | 19.9 s |
| 1 crore | 500 | 24.1 s | 61.6 s |
| 1 crore | 500, another round | 21.9 s | 65.1 s |
| 1 crore | 20,000 | 31.2 s | 75.9 s |
| 1 crore | none | 1.2 s | not run |

- The larger the table, the more it saves. At 1 crore rows a run takes 34% to 41% of the time of a full build.
- At 10 lakh rows it takes 53%, so the target of A15 (less than half) is just missed. About 5 s of each run are fixed: Spark
  starts many small jobs, whatever the size of the table.
- With 12% of the rows touched, a full build was quicker. So the limit (`models.changed_rows_limit`) is 10%, and not the
  20% of the first plan.
- The first run after Spark starts takes about 4 to 5 s more.
- The model still reads all transactions once, to find the ones of a changed card.

## A model: all rows, or only the changed ones

A customer with its address and the list of its phones: 1 crore customers, 1 crore addresses, 1.5 crore phones. 300
customers, 100 addresses and 100 phones change.

| Way | Time |
|---|---|
| Build all rows and write the whole table | 48.1 s |
| Build only the 500 touched customers, then merge them | 13.1 s |

- Both ways gave the same table (0 rows differ).
- The 13.1 s are 1.5 s to find the touched customers, 4.0 s to build their rows and 7.6 s to merge them. The merge
  here did not have the keys in its condition. With them it should take 2 to 3 s, so the run about 8 s.
- Building only the touched rows needs a filter on each input. With one filter at the end, Spark still joins all
  rows, and that step took 26.3 s.

## One day of merges, every 30 minutes

48 merges of 500 rows, with the keys in the merge condition, then one clean-up (`rewrite_data_files`).

| | Format 2 | Format 3 |
|---|---|---|
| Average merge | 1.9 s | 1.5 s |
| A query on the table, before the 48 merges | 0.7 s | 0.7 s |
| The same query after them | 1.1 s | 0.7 s |
| Clean-up | 33 s | 32 s |

So a table needs a clean-up about once a day. Format 3 keeps reads a little quicker between clean-ups, but it does
not make the merge itself cheaper.

## Iceberg's own change detection

Tried on datalake tables that PRISM's own load wrote (new, changed, gone and returned keys), with Iceberg 1.11.0 and
1.12.0. On copy-on-write tables only 1.11.0 was tried.

| Way | Result |
|---|---|
| Incremental read between two snapshots | 0 rows after a merge, with no error |
| `create_changelog_view`, merge-on-read tables (format 2 and 3) | stops with an error |
| `create_changelog_view`, copy-on-write tables | right, but each merge then takes 41.5 s and not 7.8 s |
| Row lineage (`_last_updated_sequence_number`), format 3 only | right on SCD2 datalake tables |

The change list stays the method: it works on format 2 and names the changed columns. PRISM's datalake merge also
stopped with a Spark planning error on copy-on-write tables, until one Spark setting
(`spark.sql.optimizer.runtime.rowLevelOperationGroupFilter.enabled`) was turned off.

## Part 3: a master that follows a base model

`card_transaction` as in part 2, and a master with one row for each card: the number of transactions and their total.
Its twin is the same master and builds all rows. Each round changed 400 transactions and 100 cards. After each round,
both masters had the same rows. Same machine and versions, with Spark already started.

| Rows in the base table | Rows in the master | Base, only the changed rows | Master, only the changed rows | Master, all rows |
|---|---|---|---|---|
| 10 lakh | 2 lakh | 8.0 s without column names in the list | 5.8 s | 5.4 to 5.6 s |
| 1 crore | 20 lakh | 24.8 s and 25.8 s | 10.6 s and 11.2 s | 14.2 s and 14.6 s |

What this says:
- **The gain is small for a light master**: about a quarter on 1 crore rows, and none on 10 lakh. This master is one simple
  total, so building all of it is quick. The run reads the base table three times: the old rows, the new rows, and the
  rows of the touched keys. A master with many joins has more to gain, but none was timed.
- **A master with nothing to do takes 1 second**, also just after its base model built all rows (59.8 s).
- **The change list costs the base model 0.4 s** on 10 lakh rows. On 1 crore the base took 1 to 4 s longer than in part 2.
- Naming the changed columns in the list took 1.1 s more on 10 lakh rows, so the list leaves them out (D196).
