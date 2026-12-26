---
name: conform_and_join
title: Conform and join
layers: [base]
description: Join related source objects into one clean base table with business-friendly columns.
order: 10
use_when: The main rows are in one table, and their names or details are in other tables.
needs: One main table, and the tables to look up from.
min_inputs: 1
gives:
  - One row for each row of the main table, with the same key.
  - Columns from the other tables beside it, with clear names.
  - Checks that each lookup found a match.
example: One row per settlement entry, with the currency name, a signed gross and net amount, and total fees.
---
Build one base table from the inputs. Pick the input that defines the grain (one output row per row of it) as
the driving table and LEFT JOIN the others on their keys, so no driving rows are lost. Never let a join
multiply rows: only join on a full key of the joined input. Keep the driving input's key as the model key.
Rename columns to clear snake_case business names, cast where types differ between inputs, trim strings,
and keep amounts as decimals. Prefix a column with its input's alias only when two inputs share a name.
Add business rules that check the join worked (for example that a looked-up name is not null).
