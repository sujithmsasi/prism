# Intent: a model job config names the columns its object inputs are read by

- Date: 2026-12-22
- Owner: data engineer in a domain team
- Status: approved 2026-12-22 (the runtime's ask to PRISM, a fix to an agreed contract)
- Ticket: none

## Problem
The runtime reads a model's object input by its current rows (the current-row flag and its value) and by its batch
and load time columns. An object job config carries these names in `settings`, but a model job config carries only
the audit column names. So the runtime refuses every published model that reads an object.

## Outcome
A model job config carries `settings.landing_columns` and `settings.scd2` in the same shape as an object job config,
and the pull request check catches a model published without them.

## Result checked on one real case
The seeded model `settlement_entry`, which reads the Adyen settlement detail object, published to a domain
repository: its job config names the landing and history columns from `config.yaml`, and changed names show up.

## Constraints
- D129, D155; data-standards (names come from config); tests-and-verify; company-free.

## Not in this intent
- A shared settings file that every job config points to.
