# Spec: models publish to the domain repository like ingestion objects

- Intent: `./intent.md`
- Decision: D129

## Acceptance lines
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | a published model and a linked repository | the bundle renders | spec under `_models/`, a `prism-model/v1` job config (inputs as tables, target, load, requires) and a Glue job template with the shared parameters |
| A2 | test | the runner EMR Serverless | the bundle renders | no template; the job config names the application and role parameters; the preview says why |
| A3 | test | a step with `compute: athena` | the bundle renders | `phases` lists the Athena step before the Spark steps; `requires` has `step_compute:athena` |
| A4 | test | a model edited and published twice | versions are read | the spec version goes 1, 2, 3 with who and when |
| A5 | test | the fake repository | publish | one pull request on `prism/<domain>/models/<model>-v<N>`; a second is refused while open; merged shows up to date |
| A6 | test | a model on EMR in the repository and a model pin | preview with no runner picked | keeps EMR; lock pins the job |
| A7 | test | the domain's default LUMEN release moves | an object is published | the EMR model's job config moves too (no template) |
| A8 | test | a repository written by the bundle | the check script runs | model spec digest, pin and template pass; an edited spec fails with a note; EMR template check is not applicable |
| A9 | test | a Glue model and an EMR model | the buildspec runs | only the Glue model's stack deploys; an unedited buildspec from before models is brought up to date |
| A10 | test | the UI | the dialog opens for a model and the runner changes | preview reloads with EMR, CloudFormation disappears, publish posts the runner |
| A11 | manual | the running app | open a model, Review and publish | the Domain repository panel shows; the dialog previews the files |
