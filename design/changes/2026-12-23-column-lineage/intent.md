# Intent: see where every column comes from and what uses it

- Date: 2026-12-23
- Owner: data steward
- Status: draft; reviewed with the pull request
- Ticket: none

## Problem
Nobody can see which source field a master column is made from without reading each model's SQL. A person who removes or
renames a column in a spec is told that the change is breaking, but not which models use the column. The data catalogue
needs the same answer, and today someone would type it by hand.

## Outcome
A person can pick any table or column of a domain, see where it comes from and what uses it, and export the list. Before
they approve a change to a spec, they see the models that use the columns they take away.

## Result checked on one real case
The seeded `finance_accounting` domain. `total_signed_amount` of `merchant_activity` is followed back to `amount` and
`transaction_type` of `aps.onetimetransaction`, with the SQL that makes it. Removing `amount` in the spec editor names the
models `card_transaction` and `merchant_activity`.

## Constraints
- thin-front-ends, plain-language, company-free, onboarding-and-models
- D83 (nothing comes back from LUMEN, so this is lineage of the design and not of a run), D101 (the design), D161 (sqlglot is
  pinned)
- No new dependency

## Not in this intent
- As a release reviewer, I can see the lineage in the pull request of a domain repository, and a check stops a pull request
  that breaks another model.
- As a data steward, I can write a definition for a column and mark it as a critical data element, so that both go to
  the data catalogue.
- As a person who asks PRISM, I can ask "where does this column come from" in words.

## Open questions
- OQ1 Which file layout does the data catalogue import? -> data steward. Until then the export is plain CSV and JSON.
