# Intent: show when only the agent's own examples check a line

- Date: 2026-12-18
- Owner: product owner for PRISM
- Status: approved 2026-12-18
- Ticket: none

## Problem
In a request, the agent drafts the model and, with Write example tests, also writes the worked examples that
check it. When the agent misreads the spec, its examples can carry the same misreading, so Verify shows PASS on
a wrong model. Today an example does not say who wrote it, so neither Verify, the test record nor a release gate
can tell agent-only evidence from a person's.

## Outcome
Each worked example records who wrote it (agent or person) and, for the agent's, the person who read it. Verify
marks a passing line whose only evidence is the agent's unread examples, shows their rows in place, and a person
can read them and press I read it. The test record lists such lines. The published model spec carries both fields,
so a release gate can use them.

## Result checked on one real case
On `card_transaction`, Write example tests gives `refund_is_negative`; its line shows PASS with "Only the agent's own
example checks this line" until a steward presses I read it.

## Constraints
- plain-language, thin-front-ends, tests-and-verify, decisions-log, specs-from-the-ui, company-free.
- No new dependency. The agent cannot set either field itself.

## Not in this intent
- Blocking Send to review or a release on agent-only lines: that gate belongs to IRIS.
- Who wrote request check queries (`automated_by` already says).

## Open questions
- none
