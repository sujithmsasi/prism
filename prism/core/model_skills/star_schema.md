---
name: star_schema
title: Star schema for reporting
layers: [mart]
description: Shape base or master tables into a fact or dimension at a stated grain, ready for reporting.
---
Build one mart table for reporting: a fact (events or measures at a stated grain, such as one row per merchant
per day) or a dimension (one row per business entity with descriptive attributes). State the grain first in the
requirements and make the model key exactly the grain's columns. For a fact, aggregate measures with SUM, COUNT
or MIN/MAX at that grain, keep amounts as decimals, and carry the keys of the dimensions it points to. For a
dimension, keep one row per entity and readable attribute names. Read base or master models, not raw objects,
where they exist. Add rules that the grain is unique and that measures are not null.
