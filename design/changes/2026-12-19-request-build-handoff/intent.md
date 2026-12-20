# Intent: request builds read the real rows, and the engineer owns the build after the spec

- Date: 2026-12-19
- Owner: product owner for PRISM
- Status: approved 2026-12-19
- Ticket: none

## Problem
A base model request for Adyen payments and refunds expected 50 rows (40 payments, 10 refunds, 47 settled).
Verify ran on 12 rows and four acceptance lines failed. The page said "Fix A1, A2, A3, A5. Press Fix with agent",
so the agent changed correct SQL. The three inputs had been loaded only on the Spark engine; request Build and
Verify run on the local engine, which found no local rows and read 20 sample rows per input without saying so.

After the steward accepted the spec, nobody was named for Plan, Build and Verify. The steward went on accepting
the plan and the build, queuing fixes and sending it back to Build, so the business owner did the engineer's
build and test loop.

## Outcome
- A model input loaded only on Spark is read with its real rows on the local engine.
- When an input truly has no rows anywhere, the request says which objects to load; checks that fail on sample
  rows wait for data and ask for no fix.
- Accepting the spec names the engineer, who owns Plan, Build and Verify. The steward comes back for Review, or
  when the engineer asks to change what was agreed.

## Result checked on one case
The build SQL saved on the Adyen request (build 2), run on the Spark datalake rows of the three inputs, gives 50
rows, 40 payments, 10 refunds and 47 settled; refund PSP861510511483 and payment PSP871126898040 match the
request's check cases.

## Constraints
- plain-language, thin-front-ends, tests-and-verify, decisions-log, company-free.
- No new dependency (PyIceberg already reads the Spark warehouse for the query panel).

## Not in this intent
- Running request Build and Verify on Spark or on AWS.
- Stopping the engineer from editing plan.md lines (the steward sees the plan at Review).

## Open questions
- none
