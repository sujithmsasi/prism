# Shared test cases

The rules of a load are written more than once: in PRISM's local engine, in PRISM's Spark engine, and in the AWS
runtime (LUMEN). A table that is right in PRISM is only right in AWS when all of them give the same rows. The shared
test cases check that (D221).

A case is a small load with a known answer:

- an object spec;
- the input files, in the order they are loaded;
- the rows that must be in the datalake, and in base when the spec has it, after each file.

The cases live in `shared_cases/`. Its `README.md` says how the files are laid out and how another runtime runs them.

## What the cases cover

| Group | Cases | What they show |
|---|---|---|
| Files | 8 | Changed rows get a new version; the same rows again add nothing; a file loaded before is skipped; a new column or bad data stops the load; a datalake that keeps every row; base as a copy and base with history |
| Full files | 3 | A key that the file no longer has is closed in the datalake, leaves a base copy, and is closed in a base with history (D214) |
| Change files | 8 | Two days of Qlik files; an older file that comes again (D205); an update and its delete in one file; the 21 change stories with base, without base and with base history; 40 keys with random changes |
| AWS DMS | 1 | Files without a header row: a full load, then changes |
| Time zones | 2 | Zone codes and offsets in the row (D220); `IST` stops the load |

The 21 change stories are the ones in `data/synthetic/change_stories.py`. The engine tests load them row by row, and
the cases load them as whole files.

Not covered yet: models, files in an older layout (D106), JSON files, REST API, JDBC, Salesforce and Parquet files.

## Rules

Each case has rules, such as `source:cdc`, `load:full_file`, `datalake:scd2`, `base:scd2` and `time_zone:column`.
They are worked out from the spec of the case (`prism/core/case_rules.py`), not typed. A setting where one choice
rules out the other always has a rule, also for its default, such as where a version gets its date
(`effective_date:arrival`). A setting that adds something, such as base, has a rule only when it is on. The tool
that wrote a change file has no rule: the spec names its columns and codes, not the tool. The same function gives the
rules of any object spec. So the cases that say something about an object are the ones whose rules the object uses
too.

## Commands

```
python -m prism cases check                  # every case on the local engine
python -m prism cases check --engine spark   # every case on Spark
python -m prism cases check --case qlik_two_days
python -m prism cases write                  # write the pack again from its inputs
```

`check` prints `PASS` or `FAIL` for each case. For a case that fails it names the step, the table and the first rows
that differ, and the command ends with 1.

`make verify` runs every case on the local engine, and on Spark where Spark is installed. It also writes the pack
into an empty folder and fails when one byte differs from `shared_cases/`.

## When a rule changes

1. Change the engines, with their tests.
2. Run `python -m prism cases write`.
3. Look at `git diff shared_cases/`. Every changed row must be one that the new rule means to change.
4. Commit the pack with the change. The digest of each changed case is new, so a runtime must pass it again.

To add a case, add it in `data/synthetic/shared_cases.py` and write the pack again. Use synthetic data only. The specs
of the cases are copies in `data/synthetic/case_specs/`, so a seeded spec can get another description without
changing a case and its digest.

## What a case compares

The columns of the spec, the record hash, and the history columns of a table that keeps history. Batch ids, load
times and the audit times of base are left out, because each runtime makes its own.

The row counts of each load are compared too. A runtime may report more counts than the case names.
