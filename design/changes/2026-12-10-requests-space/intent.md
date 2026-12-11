# Intent: build or change a model from a requirement through reviewed files

- Date: 2026-12-10
- Owner: data engineer or analyst who asks for a model (originator); product owner who accepts it
- Status: approved 2026-12-10
- Ticket: none

## Problem
A model built from a requirement starts today on the Models page as a skill and a prompt. There is no place to
pull a Jira story or an uploaded requirement, no agreed intent or spec before SQL is written, no record of who
wrote or accepted what, and no way for a product owner to accept the outcome without writing it.

## Outcome
An originator describes the need in their own words (or starts from a Jira story), the agent drafts intent.md and
asks only what changes the design, the originator corrects it, a product owner accepts it, and the agent drafts
spec.md with acceptance lines that a reviewer accepts once its flags are cleared; every version shows who wrote it.

## Result checked on one real case
Seeded finance_accounting domain, mock Jira story FIN-101 "Daily settled totals per merchant": Requests > Start
from Jira > Start request shows intent.md (Ticket FIN-101, the story's acceptance criteria), one question about
history; answer it, submit, accept; spec.md appears with acceptance lines and a "synthetic rows" flag; clear it
and accept; the request moves to Plan.

## Constraints
- specs-from-the-ui, thin-front-ends, engines-and-providers (no code assumes one LLM provider; rules fallback).
- D85: Jira and Confluence read through MCP, read tools only; mocked until real servers are configured.
- D47: roles are shown, not enforced; record the acceptor and flag a self-accept.
- No new dependency (.docx and .pdf readers are not approved).

## Not in this intent
- As an originator, I can take an accepted spec through plan, build, verify and evidence as request stages.
- As a product owner, I can see turnaround per stage across requests.
- As a domain team, I get the request's files in design/changes/ of the domain repo with the model's pull request.
- As an engineer, PRISM calls the organisation's Jira and Confluence MCP servers for real.

## Open questions
- OQ1 Who is the product owner per domain, and should acceptance be enforced by role? -> domain owner (role), date not set
