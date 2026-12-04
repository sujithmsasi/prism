# Publish to domain repo (D86)

PRISM is the pipeline studio. When an object's spec is published, a person can press **Publish to domain repo** on the object page: PRISM renders the spec, a job config pinned to a LUMEN release and a CloudFormation template, and opens a pull request in the domain's GitHub repository. After the domain team merges it, the repository's own workflow deploys the job to AWS, and LUMEN runs it. PRISM never deploys, runs or schedules anything in AWS, and gets nothing back from LUMEN (D83). The object page shows the pull request, its checks and, once merged, the deploy run, which GitHub reports.

This is the "domain PRs" step of `docs/aws-integration.md` (D83), with the repository links of D84, built for the end-to-end demo.

## The flow

```mermaid
sequenceDiagram
  actor Eng as Data engineer
  participant P as PRISM
  participant G as Domain repo (GitHub)
  participant A as GitHub Actions (domain)
  participant AWS as AWS (domain account)
  Eng->>P: Publish spec v3 (approve, publish, D11)
  Eng->>P: Publish to domain repo
  P->>G: read base branch tree, compare files
  P->>G: commit on prism/<domain>/<system>/<object>-v3, open PR
  P-->>Eng: PR #12 open, checks running
  G->>G: review by the domain team, merge
  G->>A: push to main runs prism-deploy.yml
  A->>AWS: OIDC role, s3 sync specs and job configs, cloudformation deploy per job
  Eng->>A: Run workflow (optional): start one job
  AWS->>AWS: Glue job or Lambda runs LUMEN with the job config
  P->>G: read PR and deploy check runs
  P-->>Eng: Merged, deployed
```

## Repository links live on the domain

A domain links one or more GitHub repositories (`repositories` in the domain spec, D84), edited in **New domain** (the Repositories step) and **Edit domain**. Each link has:

| Field | Default | Meaning |
| --- | --- | --- |
| `name` | `default` | Short name, unique in the domain |
| `repo` | | `owner/name`, or the repository's URL (kept as `owner/name`); it must exist, since PRISM only opens pull requests |
| `default` | first link | Takes every object whose source system no other link lists; exactly one link is the default |
| `systems` | none | Source systems whose objects publish to this link; a system belongs to at most one link |
| `base_branch` | `main` | Pull requests target it; the deploy workflow runs on it |
| `lumen_version` | `0.1.0` | The LUMEN release every job published through this link is pinned to |
| `root` | `prism` | The folder PRISM owns in the repository (D83) |
| `spec_path`, `job_path`, `infra_path` | see below | Paths inside `root`; `{domain}`, `{system}`, `{object}` are filled in, `{object}` is required |
| `iac` | `cloudformation` | The template renderer; Terraform or LUMEN's CDK building block can be added as other renderers |
| `glue_version` | `5.1` | For `glue_spark` jobs |
| `branch_prefix` | `prism/` | Prefix of every branch PRISM pushes (a ruleset can restrict PRISM to it) |
| `include_workflow` | true | Add the starter deploy workflow when the repository has none |

Publish picks the link for the object's source system, else the default; the publish dialog lets the person pick another link for that one pull request. A repo domain (from `specs/`) keeps its links in this workspace (`_prism/overrides/<domain>.json`, as D76 and D77 do for its other details) until they are committed to its `_domain.yaml`.

**Settings > Domain repositories** holds what is not per domain: the GitHub token (write-only, in `.env` as `PRISM_GITHUB_TOKEN`), the API URL (`github.api_url` in `config.yaml`, for GitHub Enterprise Server) and an overview of every domain's links.

## What PRISM writes

```text
<domain repository>/
  prism/                                              # owned by PRISM, generated
    prism.lock                                        # prism-lock/v1: the LUMEN release of this repository
    specs/<system>/<object>.yaml                      # the published spec, canonical YAML
    generated/
      jobs/<system>/<object>.json                     # prism-job/v1: one job config per object
      cloudformation/<system>/<object>.yaml           # one stack per job: a Glue job or a Lambda function
  .github/workflows/prism-deploy.yml                  # starter, written once; the domain owns it after that
```

Each file in the publish dialog shows its status against the base branch: **New**, **Changed**, **Unchanged** (not written), **Repo keeps its own** (the workflow, once the repository has one) or **Not compared** (no token yet). When nothing would change, the dialog says the repository is up to date and there is no pull request to open.

Two deliberate differences from the `prism-bundle/v1` sketch in D83:

- **One job config per object, not one `jobs.json`.** Two open pull requests for different objects then never touch the same file, so they never conflict.
- **`prism.lock` holds the LUMEN release only.** Spec digests are in each job config for the same reason; the lock changes only when the domain moves to another LUMEN release (an upgrade is then a pull request that changes the lock and every job config together).

### `prism-job/v1`

```json
{
  "contract": "prism-job/v1",
  "object_key": "finance_accounting.adyen.adyen_settlement_detail",
  "domain": "finance_accounting", "system": "adyen", "object": "adyen_settlement_detail", "connector": "file_csv",
  "spec": {"version": 3, "path": "prism/specs/adyen/adyen_settlement_detail.yaml", "digest": "sha256:186a..."},
  "lumen": {"version": "0.1.0", "adapter": "glue_spark", "entry_point": "lumen.entry.glue"},
  "routing": {"adapter": "glue_spark", "reason": "connector file_csv: no rule matched -> default glue_spark"},
  "settings": {"landing_columns": {"batch_id": "batch_id", "...": "..."},
               "scd2": {"columns": {"effective_from": "record_effective_date", "...": "..."}, "flags": {"current": "Y", "expired": "N"},
                        "open_end": "9999-12-31T00:00:00+00:00"}},
  "resources": {"worker_type": "G.1X", "workers": 2, "timeout_minutes": 60},
  "deploy": {"iac": "cloudformation", "template": "prism/generated/cloudformation/adyen/adyen_settlement_detail.yaml",
             "stack": "prism-finance-accounting-adyen-adyen-settlement-detail",
             "resource_name": "prism-finance-accounting-adyen-adyen-settlement-detail"},
  "schedule": {"orchestrator": "external", "freshness_tier": "end_of_day"},
  "published": {"spec_version": 3, "by": "Data engineer", "at": "2026-12-04T05:00:00+00:00"}
}
```

- **Digest**: SHA-256 of the spec file's exact bytes. LUMEN refuses to run when the spec it reads has another digest, so what runs is what was approved (D78).
- **Names from config**: landing and SCD2 column names travel in `settings`, so another organisation's standard needs no LUMEN change (CLAUDE.md data standards).
- **Engine**: chosen by the routing rules of D79 (`runtime.routing` in `config.yaml`, first match wins; default `jdbc -> glue_spark`, everything else `glue_spark` until size classes exist), or picked by the person in the publish dialog, which is recorded as the reason. The spec never names an engine. Templates exist for `glue_spark` and `lambda_pyiceberg`; `emr_serverless_spark` (Kafka, Salesforce Pub/Sub API) and `appflow` render a job config but are refused at publish until their templates exist.
- **Names in AWS**: `<environment>-prism-<domain>-<system>-<object>` with `_` turned into `-`. Lambda allows 64 characters, so a Lambda job's base name is held to 48 with a short hash when cut.

### CloudFormation

One template per job. It **creates only the job** (an `AWS::Glue::Job` or an `AWS::Lambda::Function`); buckets, roles, the warehouse and the LUMEN artefact stores are parameters, because shared infrastructure owns them (often Terraform):

| Parameter | Used by | What the domain passes |
| --- | --- | --- |
| `Environment` | both | `dev`, `preprod`, `prod`; prefixes every name |
| `JobRoleArn` | both | The job's IAM role, scoped to the domain's data |
| `DomainArtifactUri` | both | `s3://<bucket>/<prefix>` where the workflow uploads `prism/specs` and `prism/generated` |
| `WarehouseUri` | both | The Iceberg warehouse location |
| `LumenArtifactBucket` | Glue | The bucket with LUMEN's Glue releases |
| `LumenImageUri` | Lambda | The ECR repository of LUMEN's Lambda image, without a tag |

Every resource is tagged `prism:domain`, `prism:system`, `prism:object`, `prism:spec-version`, `lumen:version` and `lumen:adapter`.

## What PRISM expects from LUMEN

To hand to the LUMEN project. These names are the contract; changing one is a new major version of `prism-job/v1`.

| Artefact | Where | Notes |
| --- | --- | --- |
| Glue entry script | `s3://<LumenArtifactBucket>/lumen/<version>/glue/lumen_glue_entry.py` | Reads `--job_config_uri`, `--environment`, `--warehouse_uri`, `--business_date` (optional, default today UTC) |
| Glue wheel | `s3://<LumenArtifactBucket>/lumen/<version>/glue/lumen-<version>-py3-none-any.whl` | Installed with `--additional-python-modules`; Iceberg through `--datalake-formats iceberg` |
| Lambda image | `<LumenImageUri>:<version>` in ECR | Handler `lumen.entry.lambda_handler.handler`; env `PRISM_JOB_CONFIG_URI`, `LUMEN_ENVIRONMENT`, `LUMEN_WAREHOUSE_URI`; event `{"business_date": "YYYY-MM-DD"}` (optional) |

At run time LUMEN: reads the job config; resolves `spec.path` against the same `DomainArtifactUri`; checks `spec.digest`; refuses a `contract` major it does not know; loads the object with the load pattern the spec implies (file, CDC, JDBC, SCD2 datalake, optional base) using the names in `settings`; and writes its own run state where the control service decides (D83). Nothing comes back to PRISM.

## The domain repository: deploy with GitHub Actions and OIDC

The starter workflow (`.github/workflows/prism-deploy.yml`) runs on every push to the base branch and on demand. It assumes an AWS role through GitHub's OIDC provider, uploads `prism/specs` and `prism/generated` to `DOMAIN_ARTIFACT_URI`, then runs `aws cloudformation deploy` for every job config (no change set is a no-op). Run it by hand with `run_object` set to `<system>/<object>` to start that job after the deploy (`aws glue start-job-run` or an asynchronous `aws lambda invoke`), with an optional business date. Control-M takes over starting jobs later (D83).

Everything about the account comes from repository variables, never from PRISM: `AWS_REGION`, `AWS_DEPLOY_ROLE_ARN`, `PRISM_ENVIRONMENT`, `DOMAIN_ARTIFACT_URI`, `JOB_ROLE_ARN`, `WAREHOUSE_URI`, `LUMEN_ARTIFACT_BUCKET`, `LUMEN_IMAGE_URI`.

One-time AWS setup for the demo account (placeholders in angle brackets):

1. Add GitHub's OIDC identity provider to the account (`token.actions.githubusercontent.com`, audience `sts.amazonaws.com`).
2. Create the deploy role, trusted only by the domain repository's base branch:

```json
{
  "Effect": "Allow",
  "Principal": {"Federated": "arn:aws:iam::<account>:oidc-provider/token.actions.githubusercontent.com"},
  "Action": "sts:AssumeRoleWithWebIdentity",
  "Condition": {
    "StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com"},
    "StringLike": {"token.actions.githubusercontent.com:sub": "repo:<owner>/<repo>:ref:refs/heads/main"}
  }
}
```

   Its permissions: CloudFormation on stacks named `<environment>-prism-*`, `glue:*Job*` and `lambda:*Function*` on `*-prism-*`, `iam:PassRole` on the job role, `s3:PutObject`/`DeleteObject`/`ListBucket` on the artefact prefix, `glue:StartJobRun` and `lambda:InvokeFunction` for the run step.
3. Create the job role (Glue and Lambda trust), with read on the artefact prefix and LUMEN's artefacts and read/write on the warehouse and the Glue Data Catalog database for the domain.
4. Set the repository variables above, and create a `dev` environment in the repository (the workflow uses `PRISM_ENVIRONMENT`, default `dev`), with required reviewers for `preprod` and `prod` later (IRIS gates those, D82).

The workflow is a starter: PRISM writes it only when the repository has none and never changes it afterwards, so the domain team owns it. With a GitHub App that has no Workflows permission (D83), turn off `include_workflow` and copy the starter from a published object's preview.

## GitHub access

For the demo, PRISM uses a fine-grained personal access token from the person who publishes, with Contents and Pull requests (read and write) on the domain repositories, plus Workflows while the starter workflow is added. The pull request and commit are then the person's own, and GitHub refuses their own approval. The commit message carries `Published-by:` with the PRISM user's name. D83's GitHub App (user access tokens per person, installation token with a `Proposed-by:` trailer for agents) replaces the token later behind the same client (`prism/core/github_client.py`, standard library only, no new dependency).

PRISM keeps a record of every pull request it opened in `warehouse/_prism/domain_publish/<domain>/<object>.json` and reads the state back on the object page: open (with its checks), merged (with the deploy run's check results on the merge commit) or closed. The page polls every 30 seconds while a pull request is open or a deploy runs. A newer live spec version than the one in the repository is flagged, with Publish again.

## Demo runbook

1. Create the domain repository on GitHub (private, with a README).
2. In PRISM, Settings > Domain repositories: paste the token.
3. On the domain page, Edit domain > Link a repository: `owner/name`, LUMEN release; Test; Save.
4. On an object page: Publish to domain repo; check the files; Open pull request.
5. On GitHub: set the repository variables once; review and merge the PR; watch "PRISM deploy".
6. Back in PRISM: the object page shows Merged, then deployed.
7. Run the workflow by hand with `run_object` to start the job in AWS (needs LUMEN's artefacts for the pinned version).

## Open

- AWS account and region for the demo, and who creates the OIDC provider and the two roles.
- LUMEN's first release with the Glue entry point and the artefact names above.
- Per-object job configs versus D83's single `jobs.json` (chosen here to avoid conflicts); LUMEN's CDK building block can read either.
- Templates for `emr_serverless_spark` and `appflow`; deploying only changed stacks once domains have many jobs.
- Renaming a source system does not yet rename it in repository links' `systems`; its objects fall back to the default link.
