# Plan: a table that needs history can show how a row looked on any past day, and other tables can point to it with one key

- Spec: `./spec.md` (approved 2026-12-24)
- Branch: one `feature/prism-history-...` branch for each part, off `feature/prism-demo`
- Each part is one pull request

## Parts, in order

| Part | What a person gets | Acceptance lines |
|---|---|---|
| 1. History for the tables that need it | The type of a master, Keep history, all versions of a key on the model page, deletes that close a row | A1 to A11, A21, A22 |
| 2. Surrogate keys and links | One number to join by, also to the version of a given day | A12 to A15 |
| 3. Fill the past | Versions from before the first run, out of the datalake | A16, A17 |
| 4. Code lists | One meaning for each source code in the domain | A18, A19 |
| 5. AWS | The job config, and the ask to LUMEN | A20 |

Part 1 is needed by parts 2 and 3. Part 4 stands alone and can be left out or built at another time. Until part 5 and the
LUMEN release, tables with history run only in PRISM on a laptop.

## Commits in each part
1. Failing tests for its acceptance lines
2. Spec fields and core
3. API, CLI and pages
4. The decision, `docs/base-history.md`, repo map
5. `make verify`, test record, pull request

## Dependencies
None.

## Asks to LUMEN, once this plan is approved
- Which release can have `spec_field:model_history`? 0.14.0 is proposed
- Can the model runner split a table by the latest flag, and check it before the publish?
- Can it build a model as on a past day, to fill the past? This can come later

## Done when
- `make verify` ends `RESULT: PASS` on each part's branch head, summary pasted in the pull request
- the reviewer agent has no open findings
- the verifier agent's test record has every acceptance line PASS, or NOT OBSERVED with the reason
