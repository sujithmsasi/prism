---
name: onboarding-and-models
description: Use when work touches onboarding, base, master or mart tables. Onboarding builds the datalake only; base, master and mart are model specs built on the Models page.
---
# Onboarding = datalake only; base and master are Models

Decisions: D50, D51, D53, D71, D74, D94. Code: `prism/core/onboard.py`, `prism/core/modelling.py`, `prism/core/model_spec.py`.

## Rule
- Onboarding a source object ends at the **datalake**. It starts by asking the source type (file, JDBC, CDC Qlik,
  CDC DMS, Kafka, Salesforce Bulk API / AppFlow / Pub/Sub API).
- `base.enabled` defaults to false. A 1:1 base table exists only when the spec says so ("Also keep a 1:1 base table").
- **Base and master** are **model specs** under `specs/<domain>/models/`, designed on the Models page from one or
  more objects: UI builder, SQL, or the modelling agent with a skill and a prompt.
- Models run locally on DuckDB (and on Spark when chosen). Complex master jobs are multi-step models with
  write-audit-publish on an Iceberg branch (D94). Mart is a model layer on the same spec (D132), with the `star_schema` skill.

## Do
- Put joins, conforming and golden-record logic in a model, never in an object spec.
- Give models expected results (`tests.examples`, D101) from the business rule, not from the engine's own output.

## Do not
- Add base or master options to the onboarding wizard.
- Default `base.enabled` to true for new objects.
