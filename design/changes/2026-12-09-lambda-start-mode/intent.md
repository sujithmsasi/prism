# Intent: a Lambda job starts from the orchestrator by default; file arrival is an option per object

- Date: 2026-12-09
- Owner: data engineer in a domain team
- Status: approved 2026-12-09
- Ticket: none

## Problem
D97 renders an EventBridge file-arrival rule for every `lambda_glue_split` job, so testing the Lambda needs
EventBridge notifications on the landing bucket. Jobs in the domains are normally started by Control-M: the
Lambda checks landing, processes what is there or exits, and Control-M raises an incident when a job fails. A job
started by an S3 event has no Control-M job watching it, so a failure reaches nobody.

## Outcome
A Lambda staging job is invoked by the orchestrator unless its object chooses "start when a file lands". Choosing
file arrival adds the EventBridge rule, the catch-up schedule and failure alerts to the domain's SNS topic, which
the operations team receives.

## Result checked on one real case
Seeded `finance_accounting.fin.payment_in_transit` on LUMEN 0.3.1: Publish to domain repo renders a template with
the Lambda and the datalake Glue job only. After Starts is set to "A new landing file starts it" on the object
page, the template also has the file-arrival rule, the catch-up schedule, the Lambda's failure destination and a
Glue failure rule, all publishing to `AlertTopicArn`.

## Constraints
- deploy-through-iris (D83, D86, D87, D97): PRISM writes templates; nothing is deployed or run from PRISM.
- The start mode is a runtime setting of the job (like the LUMEN pin, D96), never in the spec (D90).
- No new dependencies. One parameter file still serves every stack.

## Not in this intent
- As a LUMEN maintainer, `lumen-launch` waits for the Glue run a Lambda started (LUMEN follow-up).
- As an operator, a Teams post from the SNS topic (set up outside PRISM: email, Amazon Q Developer in chat
  applications, or a Teams workflow).

## Open questions
- None.
