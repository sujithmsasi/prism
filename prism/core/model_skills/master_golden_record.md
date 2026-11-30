---
name: master_golden_record
title: Master golden record
layers: [master]
description: Merge base records about the same entity from several sources into one golden record.
---
Build a master table with one row per real-world entity (customer, vendor, account, legal entity). Decide the
matching key across inputs (a shared code or a normalised name: UPPER(TRIM(...))). Union or join the inputs,
then pick each attribute from the most trusted source with COALESCE in a stated order of preference. Add a
source_systems column listing where the entity was found. The model key is the master key. State the
survivorship order in the requirements. Add rules that the master key is not null and the name is filled.
