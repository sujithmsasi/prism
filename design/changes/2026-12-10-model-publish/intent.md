# Intent: models publish to the domain repository like ingestion objects

- Date: 2026-12-10
- Owner: data engineer building base and master models in PRISM
- Status: approved 2026-12-10
- Ticket: none

## Problem
Objects and run groups publish to the domain's linked GitHub repository with a job config pinned to LUMEN, a
CloudFormation template and PR checks (D86, D87, D91, D96). Models cannot: the model page has no Publish to domain
repo and no way to say whether the model runs on Glue or EMR Serverless, so base and master jobs never reach AWS.
D94 designed `prism-model/v1` and D103 the engine choice and Athena phases; neither was built for models.

## Outcome
The model page's Review and publish step has a Domain repository panel with the model's LUMEN release, and a
dialog that previews the files, lets the person pick the runner (Glue by default, or EMR Serverless) and opens one
pull request with the model spec, a `prism-model/v1` job config and, on Glue, one Glue job template. Athena steps
show as a phase before Spark. The deploy files and the PR check handle model jobs.

## Result checked on one real case
The seeded `settlement_entry` model publishes to a fake repository on Glue and on EMR Serverless; the buildspec
deploys the Glue model's stack and skips the EMR one; the check script passes on both.

## Constraints
- D86, D87, D90 (spec stays engine-free), D94, D96, D103; deploy-through-iris (PRISM opens PRs, never deploys).

## Not in this intent
- Workflow publish to Control-M (D94 step 5) and INI fragments (D95).
- LUMEN's model runner itself (a LUMEN release).
- Athena stack parameters in the shared parameter set.

## Open questions
- none
