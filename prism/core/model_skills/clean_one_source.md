---
name: clean_one_source
title: Clean one source
layers: [base]
description: Turn one source object into a clean base table, with clear names and the right types.
order: 40
use_when: You have one source table and want it tidy, with no other table joined.
needs: One table.
min_inputs: 1
gives:
  - One row for each row of the source, with the same key.
  - Clear business names, the right types and text without spaces around it.
  - Checks that the key and the main columns are filled.
example: One row per transaction. Give the columns clear names, trim the text and keep the amount as a decimal.
---
Build one base table from one input. Do not join and do not aggregate: one output row per input row, and the
model key is the input's key. Select every business column the engineer asks for, or all of them when the prompt
names none, and leave out PRISM's own audit columns. Rename each column to a clear snake_case business name.
Leave the key columns exactly as they are, apart from the name: a trimmed or changed key can make two rows
collide. In the other text columns, trim with TRIM and turn an empty text into NULL with
NULLIF(TRIM(col), ''). Keep codes in the case the source sends them, so a code list can match them later;
change the case only when the prompt asks for it. Turn a text column into DECIMAL, DATE or TIMESTAMP only when
its name and its sample values make the type clear. The sample is a few rows, so use TRY_CAST there, and say in
the requirements that a value that does not fit becomes blank; otherwise keep the column as text. Keep amounts
as decimals, never as doubles. Do not filter rows unless the prompt asks for it. Add rules that the main columns
are not null.
