# Spec: one set of test cases that PRISM and the AWS jobs both pass

- Intent: `./intent.md` (approved 2026-12-26)
- Status: approved 2026-12-26
- Decisions: adds D229; relies on D61, D64, D205, D214, D220

## Design
- Spec fields: none. A case uses an object spec as it is.
- The pack: `shared_cases/` at the root of the repository, contract `prism-shared-cases/v1`.
  - `index.json`: the contract, the column settings (landing and SCD2 names, flags, open end), and one entry
    for each case: name, title, rules and digest.
  - `cases/<name>/case.json`: the steps in order (file, time of the run, business date, status and row counts that
    must come out) and the columns that are compared in each table.
  - `cases/<name>/spec.yaml`: the object spec in canonical form.
  - `cases/<name>/files/`: the input files, loaded in the order of the steps.
  - `cases/<name>/expected/<step>_<table>.jsonl`: the rows that must be in the table after that step, one row a
    line, sorted, values written as text in one fixed way.
  - The digest of a case is a SHA-256 over the names and the bytes of its files, so a release can say exactly which
    version of a case it passed.
- Core:
  - `prism/core/case_rules.py`: `rules_of(spec)` gives the rule ids an object spec uses (`source:cdc`,
    `load:full_file`, `datalake:scd2`, `base:scd2`, `time_zone:column`, and so on). A case's rules are worked out
    from its spec with the same function.
  - `prism/core/shared_cases.py`: Pydantic models of the pack (`extra="forbid"`), `read_pack`, `run_case` (loads the
    files of a case on an engine in a folder of its own and returns the status, counts and rows after each step),
    `differences` (what is not as expected, in plain words), `write_pack` (runs each case on the local engine and
    writes the folder), `digest_of`.
  - `data/synthetic/shared_cases.py`: what goes into each case: the spec, the files and the steps. It reuses the
    generators (`generate`, `qlik_cdc`, `dms_cdc`) and the 21 change stories, and keeps its own copy of the four specs
    (`data/synthetic/case_specs/`), so a seeded spec can change without changing a case.
- API and CLI: `python -m prism cases write` writes the pack again; `python -m prism cases check [--engine local|spark]`
  runs it and prints each case with PASS or the first differences. No API route.
- UI: none.
- Engines: nothing changes in an engine. The pack is run on both.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | the pack in `shared_cases/` | each case is loaded on the local engine | status, counts and rows after every step are the ones in the pack |
| A2 | test | the pack, and Spark installed | each case is loaded on the Spark engine | the same as A1; without Spark the test is skipped and `make verify` says NOT OBSERVED |
| A3 | test | the inputs in `data/synthetic/shared_cases.py` | the pack is written into an empty folder | every file is the same, byte for byte, as in `shared_cases/` |
| A4 | test | the case `qlik_change_stories` | its last step is read | each of the 21 stories ends with the value that `tests/test_change_order.py` names, in the datalake and in base |
| A5 | test | the case `qlik_update_and_delete_in_one_file` | its last step is read | base has no row of payment 1, and the datalake has no current row of it |
| A6 | test | the case `full_file_base_history` | its second step is read | the key that the second file no longer has is closed in base and in the datalake |
| A7 | test | a pack where one expected row was changed | the case is checked | the answer names the case, the step, the table and the row that differs |
| A8 | test | every case | its rules are read | they are the rules of its spec, and the index lists the same rules and digest |
| A9 | cli | the repository | `python -m prism cases check` | every case prints PASS and the command ends with 0 |
| A10 | cli | a changed input | `python -m prism cases write`, then `git diff` | only the files of that case and `index.json` change |

## Tests to write first
- A1, A2: `tests/test_shared_cases.py::test_a_case_gives_the_expected_rows` (local and `spark`)
- A3: `::test_the_pack_is_the_one_the_inputs_give`
- A4: `::test_the_change_stories_end_with_the_value_each_story_names`
- A5, A6: `::test_an_update_and_its_delete_leave_no_row`, `::test_a_full_file_closes_the_missing_key_in_base_history`
- A7: `::test_a_changed_row_is_named`
- A8: `::test_the_index_has_the_rules_and_digest_of_each_case`
- A9, A10: `::test_the_command_checks_the_pack`, `::test_the_command_writes_the_pack`

## Standards check
- thin-front-ends: the CLI only calls `shared_cases`; the inputs live with the other synthetic data.
- engines-and-providers: the same pack runs on local and on Spark; a case names no engine.
- deploy-through-iris: nothing calls LUMEN; the pack is a folder of files.
- company-free, data-standards: synthetic rows only; column names come from the settings written in `index.json`.
- plain-language: titles, messages and the guide are in plain English.
- decisions-log: D229.

## Risks and rollback
- The pack makes `make verify` longer, most of all on Spark. The random case is kept to 40 keys.
- A change of a load rule changes expected rows. That is the point: the diff shows it, and the digest of the case
  changes, so a release that passed the old version no longer counts.
- Rollback: delete `shared_cases/`, the two modules, the command and the tests. No table, spec or job config changes.

## Not in this spec
- The check at publish (next slice).
- Cases for models, older file layouts, JSON, REST API, JDBC and Parquet.
