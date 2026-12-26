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
name such as 'blank_merchant'), a problem_detail text that says what is wrong, and the few columns a person
needs to find the row. Build problem_detail from text, whole numbers, decimals and dates with CAST(... AS
VARCHAR); do not put a double or a timestamp in it, because their text differs between engines. A missing
lookup is LEFT JOIN <lookup> ... WHERE <lookup key> IS NULL. A rule about a value that comes twice (a reference
that must be unique, or the key itself) returns one row per repeated value, never one per row: GROUP BY the
value HAVING COUNT(*) > 1, with MIN of the row key as the key and the count in problem_detail. The model key is
the row's key plus problem, so every SELECT must give each key at most once. Rows that break no rule are not in
the table, and an empty table is a good result: say so in the requirements. Name every rule in the
requirements, in plain words and in at most eight sentences. Add a rule that problem is not null.
