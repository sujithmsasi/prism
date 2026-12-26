---
name: period_compare
title: Compare with the period before
layers: [mart]
description: Show the total of each period beside the one before it, with the change as a value and in percent.
order: 30
use_when: A report asks how this month did against last month.
needs: One table with a date and an amount, or a table that has totals by period already.
min_inputs: 1
gives:
  - One row for each period and group, with its total and the total before it.
  - The change as a value and in percent.
  - A blank change for the first period, because nothing comes before it.
example: Total amount per merchant and month, with the amount of the month before and the change in percent.
---
Build one mart table that compares each period with the one before. First bring the input to one row per period
and group in a CTE: CAST(DATE_TRUNC('month', <ts>) AS DATE) AS period_start, the group columns and SUM of the
amount. Then read the earlier total with LAG(total) OVER (PARTITION BY <group columns> ORDER BY period_start)
AS previous_total. Add change_amount = total - previous_total, and change_pct = CASE WHEN previous_total IS NULL
OR previous_total = 0 THEN NULL ELSE CAST(ROUND((total - previous_total) * 100 / previous_total, 2) AS
DECIMAL(18, 2)) END. Always write that CAST: a division gives a double on one engine and a decimal on the
other. The first period of a group has NULL in previous_total and in both change columns. LAG reads the row
before, so after a period with no rows it compares with an older period: say so in the requirements. The model
key is period_start plus the group columns. Add a rule that the total is not null.
