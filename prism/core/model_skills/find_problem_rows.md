---
name: find_problem_rows
title: List rows with problems
layers: [base, master]
description: Make a table of the rows that break your rules, with the reason beside each one.
order: 70
use_when: You want a list of wrong or doubtful rows that somebody can look at and correct.
needs: One table or more, and the rules in your own words.
min_inputs: 1
gives:
  - One row for each problem found, with the key of the row that has it.
  - A `problem` column that names the rule the row breaks.
  - The values that show the problem, so nobody has to search for them.
example: List transactions with a blank merchant, an amount of zero or less, or a card that is not known.
---
Build an exceptions table: one row per input row per rule it breaks. Write one SELECT per rule and combine them
with UNION ALL. Each SELECT returns the same columns: the key of the row, a literal problem (a short snake_case
name such as 'blank_merchant'), a problem_detail text with the value that is wrong (CAST it to VARCHAR), and the
few columns a person needs to find the row. A missing lookup is LEFT JOIN <lookup> ... WHERE <lookup key> IS
NULL. A repeated key is COUNT(*) OVER (PARTITION BY <key>) > 1 in a subquery. The model key is the row's key
plus problem. Rows that break no rule are not in the table, and an empty table is a good result: say so in the
requirements. List each rule in the requirements in plain words. Add a rule that problem is not null.
