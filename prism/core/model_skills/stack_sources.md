---
name: stack_sources
title: Stack similar sources
layers: [base, master]
description: Put rows from two or more sources with the same meaning into one table, one below the other.
order: 60
use_when: Several systems send the same kind of record, and you want them in one table.
needs: Two or more tables that describe the same kind of thing.
min_inputs: 2
gives:
  - One table with the rows of every source, in the same columns.
  - A `source_system` column that says where each row came from.
  - A key made of the source and the row's own key, so two sources never clash.
example: Put the rejected payments and the returned payments in one table, with the reason and the source of each row.
---
The inputs hold the same kind of record from different systems or files. Write one SELECT per input and combine
them with UNION ALL, never plain UNION: rows are stacked, not matched, and nothing is removed. Every SELECT has
the same columns in the same order, with the same names and types: CAST where types differ, and use
CAST(NULL AS <type>) for a column an input does not have. Add a literal column source_system to each SELECT.
Use the name of the business system the prompt gives for that input. When the prompt gives none, use the
input's object name and say in the requirements that the engineer must confirm it; an alias is not a system
name. The model key is source_system plus the row's own key. When the key types differ, cast the keys to
VARCHAR; cast only text, whole numbers, decimals and dates, because the text of a double or a timestamp differs
between engines. Do not remove rows that look the same in two sources; say in the requirements that a later
model matches them. Do not turn codes into standard values here: the sources may use different codes, and a
code list does that in a later model for each source. Add rules that source_system and the key are not null.
