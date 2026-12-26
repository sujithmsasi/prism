---
name: period_summary
title: Totals by day or month
layers: [mart]
description: Add up amounts and counts for each day, week or month, split by the groups you name.
order: 20
use_when: A report needs totals for each period, and not the single rows.
needs: One table with a date, and the amounts to add up.
min_inputs: 1
gives:
  - One row for each period and group, such as merchant and month.
  - Totals and counts as columns, with the amounts kept as decimals.
  - A check that no period and group comes twice.
example: Total amount and number of transactions per merchant and month.
---
Build one mart table of totals per period. State in the requirements which date column decides the period and
that it is read in UTC. Work out the start of the period as a date: CAST(DATE_TRUNC('month', <ts>) AS DATE) AS
period_start, with 'day', 'week', 'month', 'quarter' or 'year' as asked. GROUP BY period_start and the group
columns; the model key is exactly these columns. Use SUM for amounts (decimals stay decimals), COUNT(*) for the
number of rows and COUNT(DISTINCT <key>) when the prompt asks for a number of things. Work out an average as a
total divided by a count, never as an average of averages, and CAST the result to the DECIMAL type of the
amount: a division gives a double on one engine and a decimal on the other. A period without rows has no row
in the result: say so in the requirements. Join lookups for names only on their full key. Add rules that the
totals are not null.
