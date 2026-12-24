# Intent: a few important numbers in a mart are only minutes old, and they agree with the full mart at the end of the day

- Date: 2026-12-24
- Owner: business analyst of a domain
- Status: approved 2026-12-24
- Ticket: none

## Problem
A mart gets new data only after the datalake, the base model and the master model have run, one after the other. Each of
them is a run of its own. Most numbers can wait for this. A few cannot, such as today's sales or the payments that failed
in the last ten minutes. Today a person has two poor choices: wait, or write the same logic again in a second place. Two
copies of the logic soon give two different numbers.

## Outcome
For a few chosen numbers, the analyst sees data that is only minutes old. The logic is the one of the full mart or master.
At the end of the day both show the same numbers.

## Result checked on one real case
The seeded `finance_accounting` domain has the master `merchant_activity`: sales less refunds for each merchant.
1. The engineer opens it, chooses **Make a live mart**, and ticks the total amount and the number of transactions.
2. New transactions are loaded. Nobody runs the models in between.
3. The analyst opens `merchant_activity_live`. It has the new total, and it says up to what time the data goes.
4. `merchant_activity` still has the old total, because it was not run.
5. After its next run, the end of day check compares the two and says **Same**.

## Constraints
- specs-from-the-ui, thin-front-ends, plain-language, engines-and-providers, data-standards
- D94 (models), D183 and D206 (latency and register), D196 (a model that follows a model), D204 and D209 (end of day check)
- Nothing skips the datalake for good: every row that a live mart reads also goes to the datalake
- The full mart does not change, and a failed live mart never stops a load
- Specs that do not use the new settings keep the same YAML and the same digest

## Not in this intent
- As an engineer, I can read a Kafka topic all the time, with no files (a streaming job).
- As an analyst, I get a message when a number passes a limit.
- As an engineer, I can keep every version of a live number.

## Open questions
- OQ1 Which few numbers must be minutes old, and who looks at them? -> data platform lead. Without an answer, the example
  above is used
- OQ2 How old may they be: 5 minutes, or 15? -> data platform lead. The standard of near real time is 5 minutes (D183)
- OQ3 May the dashboard show numbers that are not final yet, if they say so? -> owner of each mart
