# Intent: CDC objects pass key_unique when their changes are sound

- Date: 2026-12-08
- Owner: data engineer in a domain team
- Status: approved 2026-12-08
- Ticket: none

## Problem
A Qlik CDC load stops at staging: `key_unique` reports "1 keys with more than one distinct row". One change file
holds several changes to the same key (an insert, then updates), so the plain key test cannot pass on change files.

## Outcome
CDC objects (Qlik and AWS DMS) run key tests that fit change data by default, with no hand edits to tests.

## Result checked on one real case
Seeded `finance_accounting.payment_in_transit`: run `qlik_initial` (2026-11-29), then `qlik_changes` (2026-11-30).
Both succeed; the run shows `staging.key_unique` pass (key + `header__change_seq`), `datalake.key_unique` pass (one
current row per key) and `base.key_unique` pass.

## Constraints
- datalake-scd2 (D56, D58), CDC apply (D61, D98), generated tests (D18).
- No new dependencies; landing and SCD2 column names from config.

## Not in this intent
- As a domain engineer, LUMEN runs the same two checks in AWS (LUMEN follow-up, D109).

## Open questions
- None.
