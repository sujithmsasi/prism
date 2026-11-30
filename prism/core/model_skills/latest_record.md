---
name: latest_record
title: Latest record per key
layers: [base]
description: Keep only the newest version of each business key, for inputs that deliver changing rows.
---
The inputs may hold several versions of the same business key (re-sent files, updates, full loads). Keep
exactly one row per key: the newest by the change timestamp (updated_at, load_timestamp or a similar column),
using ROW_NUMBER() OVER (PARTITION BY <key> ORDER BY <timestamp> DESC) = 1 in a subquery or CTE. Say in the
requirements which column decides "newest" and what happens on ties. Then join any lookup inputs as in a
normal base model. Add a rule that the change timestamp is not null.
