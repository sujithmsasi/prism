---
name: transaction_master
title: One row per transaction, with all its steps
layers: [master]
description: Bring the steps of a transaction from several base tables into one row, with its status now.
order: 40
use_when: A payment or an order passes through steps, and each step is in another table.
needs: Two or more tables that share the id of the transaction.
min_inputs: 2
gives:
  - One row for each transaction, with its id as the key.
  - The time and the amount of each step, and a blank where a step has not happened yet.
  - A `current_status` column worked out from the steps that are there.
example: One row per payment with the instructed, acknowledged, rejected and returned amounts and dates, and its status now.
---
Build a master table with one row per business transaction that passes through several steps, each in its own
input. First build the list of transaction ids in a CTE: the ids of every input with UNION (distinct), each
SELECT with WHERE <id> IS NOT NULL, so a transaction whose first step is missing is still kept and a blank id
gives no row. Then bring each input to one row per transaction id in its own CTE (SUM the amounts, MAX the
time, COUNT the rows) before joining, so a join never multiplies rows. LEFT JOIN each of these to the list of
ids. Name the columns by step: <step>_amount, <step>_ts, <step>_count. Work out current_status with CASE from
the latest step that is present, and state the order of the steps in the requirements. The model key is the
transaction id, taken from the list of ids. Add rules with status to_confirm for what must hold between steps,
for example that a later amount is not larger than the first one.
