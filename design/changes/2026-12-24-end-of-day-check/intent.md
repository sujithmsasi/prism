# Intent: once a day, a person sees that the numbers are the same from the source to the mart

- Date: 2026-12-24
- Owner: data steward of a domain
- Status: approved 2026-12-24
- Ticket: none

## Problem
Each load checks its own rows, and each model checks its own table. Nobody checks the whole way. Three kinds of mistakes
stay hidden today:
- **Rows that never came.** An incremental load does not see a row that was deleted at the source, or one that was changed
  without a new `updated_at`.
- **A table that is behind.** The datalake has today's rows, but a model was not run after it.
- **Wrong logic.** A model can pass all its tests and still give a wrong total.

## Outcome
Once a day, or when a person asks, one page says for each table: the row count and the totals are the same as the step
before it, or they differ, by how much, and where to look.

## Result checked on one real case
The seeded `finance_accounting` domain has the third kind of mistake now. This was found on 2026-12-24 with the sample
database:

| Table | Transactions | Total amount |
|---|---|---|
| `aps.onetimetransaction`, sales less refunds | 40 | 290,911.84 |
| `base.card_transaction` | 40 | 290,911.84 |
| `master.merchant_activity` | 40 | **418,204.02** |

The master looks for refunds with the code `R`, but the source writes `refund`. So it adds the refunds as if they were
sales. The count is right, and all four tests of the master pass. Only the total shows it.

The steward opens the page, sees "Different: 127,292.18 too high" on `merchant_activity`, opens it, and sees the difference
for each currency. The engineer corrects the model and runs it. The next check says "Same".

## Constraints
- specs-from-the-ui, thin-front-ends, plain-language, engines-and-providers, data-standards (decimal amounts)
- D58 (business date), D63 and D64 (`control_result`), D183 (register), D94 (models and workflows)
- The check only reads. It never changes a table, and it never stops a load
- Published specs that do not use the new fields keep the same YAML and the same digest
- Many sources cannot be asked for totals. The page must say "Not checked" with the reason, never "Same"

## Not in this intent
- As an analyst, I can see a few values in a mart within minutes, and the check compares them later (the live mart).
- As an engineer, I can stop a chain when the numbers differ (a gate in a workflow that reads this check).
- As a steward, I can read the count and the total from a trailer row or a control file.
- As a support person, I get a message when a check fails (`notifications` in the spec, D63).

## Open questions
- OQ1 Does finance already have a balancing tool that compares source and reports? Then PRISM should give it these
  numbers, and not build a second page. -> data platform lead
- OQ2 May the check read a count and a total from the source database once a day, outside busy hours? -> owner of each
  source system
- OQ3 Which amounts matter for each table, and must they agree for each currency? -> data steward. PRISM proposes them, and a
  person accepts
