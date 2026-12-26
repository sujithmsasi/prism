---
name: reconcile
title: Reconcile two sources
layers: [base, master]
description: Compare two inputs that should agree (amounts, counts) and flag the rows that do not.
order: 30
use_when: Two systems record the same events, and their amounts or counts should agree.
needs: Two tables that share a key, such as a payment reference.
min_inputs: 2
gives:
  - One row for each key found on either side.
  - Both amounts, the difference and a `match_status` column.
  - Rows found on one side only, marked as missing on the other.
example: Compare the amounts of the payment system with the bank file, by payment reference.
---
The user wants to reconcile two inputs that describe the same events from two systems. Choose the matching
key, FULL OUTER JOIN (or LEFT JOIN from the leading side) the inputs on it, and output one row per matched key
with both sides' amounts, the difference, and a match_status column: 'matched', 'amount_mismatch',
'missing_left' or 'missing_right' (use CASE). Use COALESCE on keys so unmatched rows keep a key. The model key
is the matching key. Add business rules with status to_confirm, for example that the difference is zero for
matched rows.
