# Intent: every table has an owner, a speed and an expected refresh, in one register

- Date: 2026-12-22
- Owner: data platform lead
- Status: approved 2026-12-22
- Ticket: none

## Problem
Each object has a speed label (end of day, intraday, near real time), but it says nothing about how often the table
should be refreshed or how late it may be. Models have no speed at all. Nobody can see which tables run faster than
anyone needs, or which fast marts read slow inputs. A freshness dashboard has nothing to compare with, so a monthly
table looks late after a few days.

## Outcome
A person can open one page that lists every table with its owner, speed, expected refresh, allowed delay and the
masters and marts that use it, sees which speeds look wrong, and can export the list.

## Result checked on one real case
The seeded `finance_accounting` domain. `payment_in_transit` is intraday and no model reads it, so the register flags
it. The person changes it to end of day in the spec editor, publishes, and the flag goes away.

## Constraints
- specs-from-the-ui, thin-front-ends, plain-language, company-free
- D27 (spec changes are additive), D83 (`operations` design), D94 (models), D178 (child tables)
- Published specs that do not use the new fields keep the same YAML and the same digest

## Not in this intent
- As an engineer, I can load only changed keys into a model, so that a fast speed is also cheap (the change list).
- As an operator, I can have a scheduler start each table at its speed, so that the setting drives the runs.
- As a data steward, I can see which tables are late now, so that I can act on them (the freshness dashboard).

## Open questions
- OQ1 Which tool reads the export, and does it want a file or an API? -> platform owner. Both are provided.
- OQ2 Are 30 minutes (intraday) and 5 minutes (near real time) the right standards? -> data platform lead. They are
  settings in `config.yaml`.
