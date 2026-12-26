---
name: top_in_group
title: Top rows in each group
layers: [mart]
description: Rank the rows inside each group and keep the first few, such as the five largest merchants per country.
order: 50
use_when: A report asks for the biggest, the newest or the first few of something.
needs: One table with the group and the value to rank by.
min_inputs: 1
gives:
  - The top rows of each group, with a `rank_in_group` column.
  - Totals worked out first, when the ranking is by a total.
  - A clear rule for rows with the same value, written in the requirements.
example: The three merchants with the highest total amount in each currency.
---
Build one mart table with the top N rows of each group. When the ranking is by a total, first bring the input to
one row per group and ranked thing in a CTE with SUM or COUNT. Rank in a second CTE with ROW_NUMBER() OVER
(PARTITION BY <group columns> ORDER BY <value> DESC, <key of the ranked thing>) AS rank_in_group; the key at the
end of the ORDER BY decides ties the same way on every run. Keep rank_in_group <= N in the outer query with
WHERE; do not use QUALIFY. Use the N of the prompt, or 10 when it names none, and state it in the requirements
with the tie rule. The model key is the group columns plus rank_in_group. Add rules that rank_in_group is at
least 1 and that the ranking value is not null.
