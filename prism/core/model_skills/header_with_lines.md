---
name: header_with_lines
title: Header with its lines
layers: [base]
description: Join a document to its detail lines, so each line carries the columns of its document.
order: 50
use_when: One table holds the document, such as a batch or an invoice, and another holds its lines.
needs: Two tables, the header and its lines, linked by the key of the header.
min_inputs: 2
gives:
  - One row for each line, with the columns of its header beside it.
  - A key made of the line's own key, or the header key with the line number.
  - A check that every line found its header.
example: One row per remittance line, with the creditor, the currency and the amount of its payment instruction.
---
Two inputs hold a document and its detail lines. The lines input drives the grain: one output row per line.
LEFT JOIN the header on the header's full key, so a line without a header is kept and can be seen. The model key
is the line's key; when the line number is only unique inside a header, the key is the header key plus the line
number. Take every key column from the lines input, never from the header: for a line without a header the
header's side is NULL. Prefix the header's columns with the header's name (batch_date, batch_total) so nobody
reads a header amount as a line amount. Never SUM a header amount over the lines, because it repeats on every
line. When the prompt asks for a comparison of the header total with the lines, work out the line total with
SUM(...) OVER (PARTITION BY <header key>) and show both. Add a rule with status to_confirm that a header column
which is always filled is not null, so a line without its header fails the check.
