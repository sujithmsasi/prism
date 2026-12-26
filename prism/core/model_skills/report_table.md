---
name: report_table
title: One wide table for a report
layers: [mart]
description: Put the numbers and the names a report needs into one flat table, so the report joins nothing.
order: 60
use_when: A dashboard or a spreadsheet user needs one table that is ready to read.
needs: One main table, and the tables that hold the names for its codes.
min_inputs: 1
gives:
  - One row for each row of the main table, with the same key.
  - Names beside the codes, such as the card scheme beside the card.
  - Only the columns the report asked for, with clear names.
example: One row per transaction with the merchant, the card scheme, the issuer country, the amount and the month.
---
Build one flat mart table that a report reads without joins. The main input drives the grain: one output row per
row of it, and the model key is its key. LEFT JOIN each lookup on its full key, so no row is lost and none is
multiplied. Do not aggregate. Keep each code and put its name beside it; a name comes from a lookup input, never
from a CASE that lists the codes. When no input holds the names, keep the code alone and say so in the
requirements. Select only the columns the prompt asks for, with clear snake_case names a report user
understands, and leave out PRISM's audit columns. Add date parts the report filters by when asked:
CAST(DATE_TRUNC('month', <ts>) AS DATE) AS <name>_month. Read base or master models where they exist, not raw
objects. Add rules with status to_confirm that a looked-up name is not null.
