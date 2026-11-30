# Skill: platform standards

Always loaded. Every spec and every generated table follows these rules.

## Layers and names
- Layers: landing (files), staging, datalake, base. Table names: `<layer>.<domain prefix>_<system>_<object>`, snake_case (for example `base.fin_adyen_settlement_detail`).
- Column names: snake_case, no units or brackets, no reserved words.

## Tables
- Iceberg, merge-on-read.
- Landing columns on every staged row, names from config.
- Base audit columns: `created_ts`, `updated_ts`.
- When `history: scd2`: `effective_from`, `effective_to`, `is_current`; exactly one current row per key; no overlapping date ranges.
- Amounts are decimal, never float. Timestamps are stored in UTC.

## Tests generated for every object
- Key unique and not null in base.
- Required columns not null.
- Types parse at staging.
- Row counts reconcile: file → staging → datalake → base (inserted + skipped duplicates = incoming).
- SCD2 rules when history is scd2.

## Review checklist (the agent checks before showing a draft)
- Every column has a snake_case name, a source header and a type.
- The key is justified in a comment if any part can be null.
- No company, personal or environment-specific values in the spec.
