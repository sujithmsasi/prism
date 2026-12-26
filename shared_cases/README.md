# Shared test cases

Each case here is a small load with a known answer: a spec, the input files in order, and the rows that must be in
each table after each file. PRISM's two engines are checked against them in `make verify`. Any other runtime that
loads the same specs can run the same files and compare (D229). The full guide is `docs/shared-cases.md`.

- Nobody edits these files by hand. `python -m prism cases write` writes them again from
  `data/synthetic/shared_cases.py`, and the change is reviewed as a diff.
- `python -m prism cases check` runs every case on the local engine. Add `--engine spark` for Spark.
- All data is synthetic.

## What is in the folder

| File | What it holds |
|---|---|
| `index.json` | The contract name (`prism-shared-cases/v1`), the standard column names the cases were written with, and for each case its name, title, rules and digest |
| `cases/<name>/case.json` | The steps in order, and the columns that are compared in each table |
| `cases/<name>/spec.yaml` | The object spec, as PRISM publishes it |
| `cases/<name>/files/` | The input files |
| `cases/<name>/expected/<step>_<table>.jsonl` | The rows that must be in the table after that step |

## How to run a case in another runtime

1. Read `index.json`. Stop when `contract` is not `prism-shared-cases/v1`. Use the names in `settings` for the
   standard columns: it has the shape of the `settings` block of a job config.
2. For each case, start with empty tables. Read `spec.yaml`.
3. For each step, in order: load `file` with the run time `now` and the business date `business_date`. A file that
   comes a second time is the same file, so the load must know that it was loaded before.
4. After each step, compare:
   - `status` with how the load ended;
   - each number in `counts` with the same number of the load (more numbers than these are fine);
   - for each table in `tables`, every row of the table with the lines of the expected file. Take only the columns
     that `compare` names for that table. A table that no load has made yet has no rows.
5. A case passes when every step is the same. The release then lists the case with the `digest` from `index.json`.

## How a row is written

One row is one line of JSON with its keys sorted and no spaces. The lines are sorted as text.

| Value | Written as |
|---|---|
| Time | UTC, as `2026-11-30T06:00:00.000000Z` |
| Date | `2026-11-30` |
| Decimal | Text without zeros at the end: `5`, `1137.25` |
| Whole number, true or false | As JSON |
| Blank | `null` |

Batch ids, load times and the audit times of base are not compared. Each runtime makes its own.

## The digest of a case

A SHA-256 over every file of the case folder. The paths are taken from the case folder with `/` and sorted as
text. For each file: the path, a line end, the SHA-256 of its bytes as hex, and a line end. When a rule changes, the expected rows
change and so does the digest. A release that passed the old version of a case has not passed the new one.
