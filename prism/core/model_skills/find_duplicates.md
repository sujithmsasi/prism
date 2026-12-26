---
name: find_duplicates
title: Find the same thing entered twice
layers: [master]
description: Group the rows of one source that describe the same customer, vendor or account, and mark one to keep.
order: 50
use_when: One source has the same customer, vendor or account under two or more ids.
needs: One table with a name or a code to match on.
min_inputs: 1
gives:
  - Every row of the source, with the id of the group it belongs to.
  - A mark on the one row to keep in each group, and the number of rows in the group.
  - The matching rule written in the requirements, for a person to confirm.
example: Find beneficiaries entered twice with the same name and bank account. Keep the newest row of each.
---
One input holds the same real-world entity under several ids. Keep every input row and add what a person needs
to merge them; do not drop rows. In a CTE, build match_key from the columns the prompt names, made comparable
with UPPER(TRIM(...)) and REPLACE for spaces and punctuation; do not use fuzzy or engine-specific text
functions. Rows with the same match_key are one group. A row whose match_key is NULL or empty must be a group
of its own, and a window puts all NULL values in one partition, so never partition by match_key alone: use
group_key = COALESCE(NULLIF(match_key, ''), '#' || CAST(<id> AS VARCHAR)) and partition by group_key. Add
group_id: the id of the row to keep in the group, with FIRST_VALUE(<id>) OVER (PARTITION BY group_key ORDER BY
<newest or most complete first>, <id>). Add is_kept: 'Y' for that row and 'N' for the others, with ROW_NUMBER()
over the same partition and order, and group_size with COUNT(*) OVER (PARTITION BY group_key). State the match
rule and the order that picks the row to keep in the requirements. The model key is the input's key. Add rules
that group_id is not null and that is_kept is 'Y' or 'N'.
