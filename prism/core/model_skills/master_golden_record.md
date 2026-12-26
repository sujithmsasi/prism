---
name: master_golden_record
title: Master golden record
layers: [master]
description: Merge base records about the same entity from several sources into one golden record.
order: 10
use_when: Several systems each hold a part of the same customer, vendor or account.
needs: Two or more tables about the same kind of thing, with a shared code or name.
min_inputs: 2
gives:
  - One row for each real customer, vendor or account.
  - Each value taken from the source you trust most.
  - A `source_systems` column that says where it was found.
example: One row per merchant from the payment system and the finance system. Take the name from finance first.
---
Build a master table with one row per real-world entity (customer, vendor, account, legal entity). Decide the
matching key across inputs (a shared code or a normalised name: UPPER(TRIM(...))). Union or join the inputs,
then pick each attribute from the most trusted source with COALESCE in a stated order of preference. Add a
source_systems column listing where the entity was found. The model key is the master key. State the
survivorship order in the requirements. Add rules that the master key is not null and the name is filled.
