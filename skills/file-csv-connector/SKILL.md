# Skill: file CSV connector

Use when a spec's `source.connector` is `file_csv`.

## Drafting the source block
- `location`: the landing prefix for this object, `landing/<domain>/<system>/<object>/`.
- `file_pattern`: a glob that matches the delivered file names and nothing else.
- `load_mode`: `incremental_file` when each file is a new delta; `full_file` when each file replaces the last.

## Drafting columns from a profile
- One entry per header column, in file order. `source` is the exact header text; `name` is snake_case without units or brackets.
- Types: whole numbers → `int`; money → `decimal(18,2)`; rates → `decimal(18,8)`; dates with times → `timestamp`; everything else → `string`.
- Mark `required: true` only when the profile shows no nulls AND the column is part of the key or identifies the record.
- Add a `pattern` only for codes with a fixed shape (for example currency codes `^[A-Z]{3}$`).

## Choosing a key
- Prefer the smallest set of columns that is unique across the whole sample.
- If a candidate column is null for some record types, keep it but add columns that make those rows unique; say so in a comment.
- Never use row number or file name as part of the key.

## Landing and schema changes
- Every row gets the landing columns from config (batch, load time, record hash, op type, schema version, source file).
- `schema_change: stop_and_flag` by default: a new, missing or retyped column stops the load and records a schema event.
