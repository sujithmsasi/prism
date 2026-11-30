---
name: reconcile
title: Reconcile two sources
layers: [base, master]
description: Compare two inputs that should agree (amounts, counts) and flag the rows that do not.
---
The person wants to reconcile two inputs that describe the same events from two systems. Choose the matching
key, FULL OUTER JOIN (or LEFT JOIN from the leading side) the inputs on it, and output one row per matched key
with both sides' amounts, the difference, and a match_status column: 'matched', 'amount_mismatch',
'missing_left' or 'missing_right' (use CASE). Use COALESCE on keys so unmatched rows keep a key. The model key
is the matching key. Add business rules with status to_confirm, for example that the difference is zero for
matched rows.
