# Intent: a table that needs history can show how a row looked on any past day, and other tables can point to it with one key

- Date: 2026-12-24
- Owner: data engineer of a domain
- Status: approved 2026-12-24
- Ticket: none

## Problem
The datalake keeps every version of every source row. The clean tables built from it cannot: each base and master model keeps
only the latest row for each key. For a gold master this is right. For a transaction master it is not. When a customer moves
to another region, last year's sales move with the customer in every report. To get the old answer, a person has to join the
raw versions of many source tables by hand.

Two more things are done by hand in each model today. To join two tables, a person writes all the key columns again, and
a small difference in type (`1001` and `1001.00`) loses rows without a message. And each model has its own `CASE` for
source codes such as `R` for refund, so two models can give one code two meanings.

## Outcome
Each table says if it keeps history. A gold master never does, a transaction master does, and for a component master the
engineer chooses. A table with history keeps each old version with its start and its end. Other tables point to a row, or to
the version of a given day, with one key column that PRISM fills.

## Result checked on one real case
The seeded `finance_accounting` domain has the base model `card_transaction`, which joins transactions and cards.
1. The engineer makes a component master of the cards, `payment_card`, ticks **Keep history** and runs it.
2. A card gets another issuer country in the source. The card is loaded, and the model runs again.
3. `payment_card` shows two versions of this card: the old one with its end, and the new one marked as latest.
4. The engineer makes a transaction master from `card_transaction`, and links it to `payment_card` as on the transaction
date.
5. Old transactions show the old country, and new ones the new country.

## Constraints
- datalake-scd2 (D56, D58): the same column names from config, `record_effective_date`, `record_expiration_date` and
  `latest_row_indicator`, in the same table
- specs-from-the-ui, thin-front-ends, plain-language, engines-and-providers, data-standards
- D94 (the setting `history: scd1 | scd2` was planned there), D187 (change list), D192 (only the changed rows), D209 and D211
- A gold master keeps only the latest row. A transaction master keeps history. A component master may keep it
- A model that reads a table with history gets the latest rows, unless it asks for more. So no present model changes
- Specs that do not use the new settings keep the same YAML and the same digest

## Not in this intent
- As an engineer, I can give a mart history.
- As a data steward, I can remove one person's old versions from every table.
- As an engineer, I can match customers from two source systems and give them one key.

## Open questions
- OQ0 May a base table keep history? -> settled 2026-12-24: yes, a choice for each base table, and it is off at first
- OQ1 Which tables need history first, and does a report need it by day or by each change? -> data platform lead. Without an
  answer, by run
- OQ2 Does the organisation have a standard for surrogate keys: a number or a text, and a column name? -> data
  architect. Without an answer, a number, named `<model>_sk`
- OQ3 How long must old versions be kept? -> owner of each table. Without an answer, always
