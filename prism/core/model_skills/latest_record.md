---
name: latest_record
title: Latest record per key
layers: [base]
description: Keep only the newest version of each business key, for inputs that deliver changing rows.
order: 20
use_when: The source sends a record again each time it changes, and you need only the newest one.
needs: One table with a key, and a column that says when the row changed.
min_inputs: 1
gives:
  - One row for each key, the newest one.
  - The rule for "newest" written in the requirements, with what happens when two rows tie.
  - A check that the change time is filled.
example: Keep the newest row of each card by `updated_at`, with the card scheme and the issuer country.
---
The inputs may hold several versions of the same business key (re-sent files, updates, full loads). Keep
exactly one row per key: the newest by the change timestamp (updated_at, load_timestamp or a similar column),
using ROW_NUMBER() OVER (PARTITION BY <key> ORDER BY <timestamp> DESC) = 1 in a subquery or CTE. Say in the
requirements which column decides "newest" and what happens on ties. Then join any lookup inputs as in a
normal base model. Add a rule that the change timestamp is not null.
