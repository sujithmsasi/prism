---
name: running_total
title: Running total
layers: [mart]
description: Add each amount to all the earlier ones, to show a balance or the total so far.
order: 40
use_when: A report needs a balance over time, or the total so far in a month or a year.
needs: One table with a date and an amount.
min_inputs: 1
gives:
  - One row for each day and group, with the amount of the day and the total so far.
  - A total that starts again for each month or year, when you ask for it.
  - A check that the total so far is never blank.
example: Amount per merchant and day, with the total so far in the month.
---
Build one mart table with a running total. First bring the input to one row per period and group in a CTE
(period_start as a date, the group columns, SUM of the amount), so the order inside a group has no ties. Then
add the total so far with SUM(amount) OVER (PARTITION BY <group columns> ORDER BY period_start ROWS BETWEEN
UNBOUNDED PRECEDING AND CURRENT ROW) AS running_total. Always write the ROWS frame. When the total starts again
each month or year, add CAST(DATE_TRUNC('month', period_start) AS DATE) to the PARTITION BY and say so in the
requirements. A period without rows has no row; the total carries on at the next period that has rows. The
model key is period_start plus the group columns. Add a rule that running_total is not null.
