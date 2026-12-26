---
name: deploy-through-iris
description: Use when work touches publishing, deployment, LUMEN or release flow. PRISM opens pull requests to domain repos and never deploys; every deployment goes through IRIS.
---
# All deployments go through IRIS; PRISM opens PRs and does not deploy

Decisions: D78, D82, D83, D86, D87, D90, D96. Code: `prism/core/domain_publish.py`, `prism/core/job_bundle.py`, `prism/core/lumen_pins.py`.

## Rule
- PRISM is the pipeline studio. **Publish to domain repo** opens a pull request in the domain's own repository with
  the canonical spec, a job config pinned to a LUMEN release and a CloudFormation template.
- PRISM never deploys, runs or schedules anything in AWS, and receives nothing back from LUMEN.
- The domain repo's pipeline deploys. Every deployment to preprod and prod is gated by **IRIS** (release
  governance, owned by Data Operations). LUMEN upgrades ride normal publish pull requests.
- LUMEN is the versioned runtime library. A job config pins a release; Publish checks the spec against that
  release's capability manifest (`lumen-release.json`).
- Products stay separate: PRISM (this repo), LUMEN (runtime), IRIS (release governance). Design for them here,
  build them in their own repos.

## Do
- Keep anything that talks to AWS behind generated files in the domain repo, not in PRISM code.
- Keep job configs and `prism.lock` in step when a spec, a pin or a run group changes (D92, D96).

## Do not
- Add a deploy button, AWS credentials use for deployment, or a direct call from PRISM to an AWS job.
- Read run results from LUMEN into PRISM (a read-only status view is an open question, not a feature).
- Build IRIS or LUMEN features inside this repo.
