# JSON files of any size: split first, load only what changed (D178)

PRISM reads JSON files with nested lists, such as a customer master (MDM) export. The file can be larger than the
memory of the machine. The local run, onboarding, the spec editor and both engines work today. PRISM also
writes the files that publish such an object to AWS. Publishing them waits for a LUMEN release (last section).

## The short answer

1. **Do not give the whole file to Spark.** A small program reads the file from start to end and holds one record at a
   time. In tests up to 4 GB, memory stayed under 160 MB.
2. **Leave out what did not change.** The program keeps a short hash of every record from the last load. A daily
   export mostly repeats itself, so most records stop here.
3. **Write the rest as small parts.** Each part has at most 20,000 records or 128 MB of JSON, one record per line.
4. **First load: prepare the parts at the same time, save once.** Nothing has to be compared, so the parts do not wait
   for each other.
5. **Every later load: part by part.** Each part becomes rows for the object's table and for one table per nested list (addresses,
   phones). The load is the normal one: staging, tests, then the datalake with history.

```
export file ──> read one record at a time ──> same hash as last time? ── yes ──> leave it out
 (any size)                                          │ no
                                                     v
                              part-00001.jsonl.gz, part-00002.jsonl.gz, ...
                                                     │ one part at a time
                                                     v
                       customer   customer_address   customer_phone   customer_source_record
```

## Why Spark struggles with these files

Spark can cut a file with **one record per line** into pieces and read them on many workers. It cannot cut **one long
JSON list**. One worker task must read all of it, and that task needs memory for it. More workers do not help. Spark
also has no memory of yesterday's file, so a full export is opened, flattened and merged in full every day.

Measured on 2026-12-22 with synthetic files, on one cloud machine with 4 cores. The Spark test finds the schema,
flattens one list and hashes every record. PRISM reads, hashes, compares and writes the parts, on one core.

| File | Spark 4.1.4, 4 cores | PRISM splitter, 1 core |
| --- | --- | --- |
| 1 GB, one record per line | 18 s in 8 tasks, 4 GB of memory given | 17 s, 71 MB of memory used |
| 1 GB, one long list | 40 s in 1 task with 4 GB; out of memory with 1 GB | 21 s, 159 MB of memory used |
| 4 GB, one long list | **Out of memory** with 4 GB | 89 s, 159 MB of memory used |
| 1 GB, second day, nothing changed | The same work again | 2 s (lines) or 14 s (long list) |

The whole load, from the file to all four tables, was measured too. This is the local engine with a 1 GB file (one long
list, 57,338 records, 367,531 rows in four tables on day 1):

| Day | Records loaded | Time | Memory used |
| --- | --- | --- | --- |
| Day 1, everything is new | 56,192 | 125 s | 876 MB |
| Day 2, about 4% changed | 2,300 | 25 s | 589 MB |

So Spark is a fair choice for one record per line on the first load. The gain there comes from the second day on.

## The first load

The first load is the heavy one: every record is new, and the file fills many tables. PRISM does it in three steps.

1. **Split** the file once, as above.
2. **Prepare** the parts at the same time, four by default (`json_files.workers`). One process opens one part, fills all
   tables from it in one pass, runs the staging tests and writes one small Parquet file for each table.
3. **Save** each table once. Its small files are joined first, because each later load looks into every file of a table.

Nothing is in the tables before step 3. So wrong data in one part loads nothing.

**After a stop**, run the same file again. The split and the finished parts are still on disk, and only the missing
parts are prepared. A part that failed is prepared again. This holds for the same file under the same name, the same
spec and the same business date. Otherwise, and with Reprocess, the load starts from the beginning. A stop in step 3
can leave some tables filled and the record's own table empty. The same load then saves only the other tables. Any other
load empties the filled ones first, so no list item stays without its record.

A record that is in the file more than once gives one row, with its last values. A later load can give two versions of
it, when the two are in different parts. The current row is the same in both.

Measured on 2026-12-22 on one cloud machine with 4 cores, with the local engine. The synthetic file is a 1.0 GB `.gz`
with one long list. It is 8.2 GB unpacked, with 95,753 records, 1,090 columns and 49 tables (`json-sample --wide`).

| Step | Time | Memory at most |
| --- | --- | --- |
| Split into 62 parts | 155 s | 231 MB |
| Prepare the parts, 4 at the same time | 230 s | 3.1 GB for the 4 processes together |
| Join the files and save 49 tables, 5.6 million rows | 31 s | under 3.1 GB |
| **All** | **about 7 minutes** (8 in a second run) | |

The first run was killed after 30 of the 62 parts. The second run did only the other 32, then saved. Every row was there
once. A second kill, with 19 of the 49 tables saved, ended the same way. A file with only 2,000 changed records then took 45 to 57 seconds, and records not in it stayed open.

The first load works this way in the local engine, for an object without a 1:1 base table, and only while its tables are
empty. The Spark engine loads part after part.

On Spark, a small file with four tables takes about 20 seconds on the same kind of machine, most of it for planning the
queries of each table (D184).

## Tables only where they are needed

The split works from the shape of the file, so no field name is known to the code. Each list has one of three choices:

| Choice | Use it when | Suggested for |
| --- | --- | --- |
| Its own table | People filter, join or count the items | A list whose items have named fields |
| One column, as JSON text | The list is only looked at now and then | A list of plain values, of lists, or a mix |
| Leave out | Nobody needs it. The landed file still has it | Never |

The choice is made at onboarding, and can change later in the spec editor. "Keep as one column" turns a table into a
column. "Find lists without a table" reads the newest file and offers a table for each list that has none. A new table
fills from the next load. A record that is not in that file gets its rows when it comes again.

How each shape is read:

| Shape in the file | What PRISM suggests |
| --- | --- |
| An object inside the record | Its values are columns of the same table |
| A list of objects, at any depth | A table, linked to the table around it |
| A list of plain values, such as `["a", "b"]` | JSON text. As a table it has a place and a value |
| One item sent without a list, where other records have a list | A list with one item |
| A list that is always empty in the sample | Nothing. Its first items are flagged as a new attribute |
| The whole file is one record | Set "Where the records are" to "The file itself" |
| Field names that are ids or dates, such as `{"2026-01-01": {...}}` | One column for each name. Not handled well yet, see Limits |

REST API objects have the same choices and use the same loader (D179, `docs/rest-api-ingestion.md`).

## File layouts

The reader finds the layout from the first characters. No setting is needed for the first two.

| Layout | Looks like | Setting |
| --- | --- | --- |
| One record per line | `{...}` on each line | none |
| One long list | `[ {...}, {...} ]` | none |
| A list inside one object | `{"entities": [ {...} ]}` | `records_path: "$.entities"` |
| Records one after another | `{...}{...}` | none |

A file can be plain, `.gz` or `.zip`. A zip may hold several files, and they count as one export.

The whole file is split before anything loads. If the file is cut off or broken, the run stops with the place of the
fault, and no table changes. If the load itself stops, the next run carries on from the first part that is not loaded.

## What the spec holds

Shortened from the seeded example, `specs/finance_accounting/customer_mdm/customer.yaml`:

```yaml
source:
  system: customer_mdm
  connector: file_json
  file_pattern: "customers_*"
  records_path: "$"                       # the file itself is the list
  values: {winner_flag: ov, value_field: value}   # each attribute is a list, and one value wins
  keep: {path: "$.type", equals: entityTypes/Individual}
  deleted_when: {path: "$.status", equals: deleted}
  updated_column: source_updated_at       # a new time alone does not make a new version
columns:
- {name: customer_uri, source: "$.uri", type: string, required: true}
- {name: last_name, source: "$.attributes.LastName", type: string}
- {name: email_count, source: "$.attributes.Email", type: int, pick: count}
key: [customer_uri]
child_tables:
- name: address                           # makes the table customer_address
  path: "$.attributes.Address"
  key: [address_uri]
  columns:
  - {name: address_uri, source: "$.uri", type: string, required: true}
  - {name: city, source: "$.value.City", type: string}
```

- **`source` of a column** is a path in the record. When the path holds a list of values, the winner is taken. If no
  value is marked as the winner, the column is blank.
  `pick` changes that: `first`, `all` (all values as JSON text), `count`, or `json` (the whole list as the file has it).
- **A child table** has one row for each item. It carries the key of its record and has its own history. When an
  address is gone from a changed customer, its row is closed. `@index` gives the place in the list, for items that
  have no id.
- **A list inside a list** gets its own table too: `path: "$.attributes.Products[].value.Prices"`. In its columns,
  `@parent.uri` is a value of the item around it, and `@parent_index` is the place of that item. Onboarding suggests
  these tables with the column that joins them to the outer table.
- **A column that stays in staging.** `staging_only: true` on a column of the record or of a child table keeps it out of
  the datalake. Staging still has it (D182).
- **Deleted records.** `deleted_when` closes a record that the file marks as deleted. With `load_mode: full_file`, a
  record that is missing from the file is closed too.
- **New attributes** do not stop the load. They are flagged on the object page, and Review in spec editor adds them.
  This includes attributes inside list items. The sample of a wide file misses the rare attributes, so the first load
  flags the ones that were not in it. What the sample had and the spec left out is not flagged. In a large part, the first 2,000 records are checked and then every 50th.

## On screen

- **Add source data, JSON files.** Give a sample. For a file over 8 MB the browser sends only its first part. PRISM
  suggests the place of the records, the key, the winner mark, the kind of record, the columns and the child tables. All
  columns of the sample are drafted, up to 2,000 in one table. A group with one winner inside a list item, such as the
  geo location of an address, gives columns of that item.
- **Many columns and tables.** A list of over 50 columns shows 50 at a time and has a box to find one. With more than six
  tables, each is closed until it is opened.
- **Spec editor.** Every setting above can be edited in the form.
- **Object page.** Run now shows how many records were read, how many were unchanged, and the change in each table.
  The Data tab and the query page show the child tables, and the table list counts the rows of the layer and engine on
  screen. Models can use them as inputs.

## Try a real file

The splitter also works alone, without a spec and without a database. The file stays on the machine.

```
python -m prism json-split FILE --out DIR --key '$.uri'
```

It prints the layout, the number of records, the speed and the lists it found. Add `--index DIR/index.db` and run it on
the next day's file to see how much really changed. `python -m prism json-sample --out FILE --mb 1000 --layout array`
writes a synthetic file of any size. Add `--wide` for records with about 1000 attributes in about 50 tables.

## On AWS

PRISM writes the job config and the stack (D180). LUMEN has to build the program that runs in it. Nothing has run on
AWS yet. The adapter, `json_split`, puts one step in front of the split load of D97:

1. Control-M starts the job through `lumen-launch` (D95, D113). A Lambda opens the export as a stream from S3. The file
   is never copied to the Lambda's disk. A zip is read with range requests, because its list of files is at the end.
2. It writes parts to `_prism/json/<domain>/<system>/<object>/parts/<batch_id>/` in the landing bucket and keeps the
   index file `index.db` beside them. This is outside the object's landing folder, so a file pattern never finds a part.
3. After 25 of the Lambda's 30 minutes it saves its place and answers "more" (exit code 42, as in D176). The next call
   carries on from the byte after the last record. For a `.gz` or `.zip` file it must unpack from the start again, which
   is quick because nothing is parsed.
4. **First load:** each part goes to its own Lambda, as in "The first load" above, and all of them run at the same time.
   One last step joins the files and saves each table once. A part that fails is run again alone. Spark is not needed.
5. **Later loads:** the parts load through D97's split, on the Lambda for a small day and on Glue for a heavy one.

One core is enough because the file can only be read in order. When an export comes as several files, each file can
have its own Lambda, and they run at the same time.

### What PRISM publishes

The stack has one Lambda and one Glue job, the same two as D97. The Lambda gets 30 minutes, 3,008 MB of memory and 10 GB
of disk for the index. It also calls itself, once for each part of a first load, so the job role needs
`lambda:InvokeFunction` on it. It reads, writes and deletes files under `_prism/json/` in the landing bucket.

The job config has the `split` section of D97, without `whole_run_on_glue_above_mb`: Glue loads rows from staging and
never opens the JSON file. A `json` section says the rest:

```json
"json": {
  "landing": {"bucket_parameter": "LandingBucket"},
  "split": {"part_records": 20000, "part_mb": 128,
            "parts_prefix": "_prism/json/<domain>/<system>/<object>/parts/",
            "index_key": "_prism/json/<domain>/<system>/<object>/index.db"},
  "save_place_after_seconds": 1500,
  "more_exit_code": 42,
  "first_load": {"when": "tables_empty", "parts_at_the_same_time": 20}
}
```

The part sizes come from `json_files` in `config.yaml`. The time limit and the number of parts at the same time come from
`runtime.json_split`. A too large number is
cut to 256 MB a part and 100 parts at the same time. Only Control-M starts the job. A new file or the "Start one job"
step of the GitHub workflow cannot start it, because nothing would run it again after "more".

The publish page shows these files today. It refuses to publish them until the job is on LUMEN 0.8.0 or later.

### What it may cost

**An estimate from local speed and list prices. Nothing has run on AWS yet.** Basis: 45 MB of JSON per second on one
core (the 4 GB test above), a Lambda with 2 GB of memory at $0.0000166667 per GB-second, US East, prices read on
2026-12-22 ([Lambda](https://aws.amazon.com/lambda/pricing/), [Glue](https://aws.amazon.com/glue/pricing/)). S3
requests and storage are left out. Sizes are of unpacked JSON.

| Export size, read in full each day | Reading time | Lambda calls | Lambda cost a day |
| --- | --- | --- | --- |
| 10 GB | 4 minutes | 1 | about $0.01 |
| 100 GB | 37 minutes | 2 | about $0.07 |
| 500 GB | 3 hours | 8 | about $0.37 |

**The first load** of the wide file above (1 GB as `.gz`, 8.2 GB unpacked, 49 tables), on the same basis:

| Step | Work measured here | Lambda cost with 2 GB of memory |
| --- | --- | --- |
| Split | 155 s on one core | about $0.01 |
| Prepare 62 parts | about 15 s on one core for each part | about $0.03 |
| Join and save | 31 s on 4 cores | about $0.01 |
| Write about 3,000 small files to S3, at $0.005 per 1,000 | | about $0.02 |
| **Total for one first load** | | **about $0.07, or $0.12 if a Lambda core is half as fast** |

The load of the changed records comes on top. If a day is heavy enough for Glue, 2 workers cost $0.88 an hour. So the
size of the daily change decides the total, not the size of the file. As a yardstick, a Glue bill of $100 a day buys
227 worker-hours at $0.44.

The Lambda core may be slower than the test machine. Twice as slow doubles the small figures in the table.

## Ask the export's owner first

These options cost nothing here and save the most, when the exporting platform has them:

1. **Only what changed**, by a "changed since" filter. Then no file repeats the whole customer base.
2. **Only the winning values**, when the other values are not used downstream.
3. **Several smaller files** instead of one. Each can be read at the same time.
4. **One record per line** instead of one long list.

A file with only changes never closes the records it does not have (`load_mode: incremental_file`, the default). A
changes-only export needs a way to see deletes: a status in the record, or a full export once a week or month.

## Limits

- `load_mode: full_file` needs the whole export in one file or one zip. With several files a day, use
  `incremental_file` with `deleted_when`. Otherwise records in the other files would look deleted.
- A file with one record per line that is cut off exactly at the end of a line looks complete. With `full_file`, the
  records after the cut would be closed. The other layouts have an end mark, so a cut is always seen. Prefer
  `deleted_when` for files with one record per line.
- A file whose bytes are the same as a file loaded before is skipped, as for CSV. Use Reprocess to load it again.
- The place in a list (`@index`) counts over the whole record. When an item near the start goes, the places after it
  move, and those rows change. An id in the item is a better key.
- New values inside a group of a list item, such as a new field of the geo location, are not flagged.
- An object whose field names are data, such as ids or dates, gives a column for each name. Use one column with the path
  of the object instead. Its JSON text then holds all of them. A table with one row for each name is not built.
- A record must be an object with named fields. A file of plain lists, such as `[[1, "a"], [2, "b"]]`, is refused.
- One record must fit in memory. A record of a few MB is fine.
- A record counts as changed when its text changes, also when only the order of its fields does. The datalake then
  finds no real change and adds no version, so this costs time, not wrong data.
- The hash index needs about 150 bytes a record: 1.5 GB for 10 million records. If it is lost or the spec changes, the
  next run compares every record with the datalake instead. Nothing is loaded twice.
- The sample is always drafted by rules. The AI draft is not used for JSON yet.
- A JSON object cannot join a published run group yet.

## What differs from D103

D103 planned a `flatten` block and unchanged records dropped inside Spark or Athena. Reading the file was still left to
Spark, which is the step that fails on one long list. The change is found before Spark now. The flatten settings moved
into `columns` and `child_tables`, so a JSON column has types, tests and labels like any other. The optional long
table of undeclared attributes is not built, because new attributes are flagged and can be added with one click.

## What LUMEN needs

| Capability | What it does |
| --- | --- |
| `source_type:file_json` | Reads `records_path`, `values`, `keep`, `deleted_when`, `updated_column`, JSON paths and `pick` |
| `child_tables` | Loads several datalake tables in one batch and closes the child rows a changed record no longer has |
| `json_first_load` | Parts prepared by many Lambdas at the same time, then one save for each table |
| `runner:json_split` | The Lambda above. `prism/connectors/file_json` uses only the standard library, so it can be copied as it is |
| `json` section of `prism-job/v1` | Reads the settings above. The Lambda's `run` step answers "more", and `lumen-launch` turns that into exit code 42 |

Proposed for LUMEN 0.8.0, or earlier beside the split load. Until the pinned release has it, PRISM refuses to publish a
JSON object and says why.

## Assumptions and open questions

The design works for either answer. The answers decide the settings and the real cost.

1. How big is one export, and how many files is it?
2. Is it one long list or one record per line? Is it zipped?
3. Is it a full export or only changes? How do deletes show?
4. How many records change on a normal day?
5. Which nested lists are used downstream? Lists that nobody reads do not need a table.
