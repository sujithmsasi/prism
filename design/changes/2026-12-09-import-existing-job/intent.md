# Intent: Import an existing job as a draft multi-step model

- Date: 2026-12-09
- Owner: data engineer in a domain team
- Status: approved 2026-12-09 (design D94)
- Ticket: none

## Problem
Most masters and some complex base tables already exist as long hand-written PySpark scripts. Rebuilding each one
in the designer by hand is slow, and the script's boilerplate (session setup, hash and anti-join, create-or-merge,
processed flags, audit tables, hard-coded environment values) hides what the job actually computes.

## Outcome
From the Models page, a person pastes or uploads a script and gets a draft multi-step model: one step per
temporary view (typed where recognised), physical tables matched to the catalog, boilerplate replaced by
declarations with the line it came from, and a list of questions that need a person's decision.

## Result checked on one real case
A synthetic legacy master script (`tests/fixtures/legacy/merchant_master_job.py`) imports as four steps
(latest per key, SQL, aggregate, SQL), a merge load on `merchant_account`, eleven replacements and eight
questions, and the draft previews with 20 rows in every step.

## Constraints
- D94 design, D115 multi-step models; the script is data and never runs; no new dependencies (sqlglot approved).
- Org-specific names in a script stay in the person's workspace draft, never in this repository.

## Not in this intent
- As a domain engineer, an agent refines the draft (more typed steps, names, descriptions) from the same findings.
- As a domain engineer, I compare the draft's output side by side with the legacy table.

## Open questions
- Listed under D116 in `docs/decisions.md`.
