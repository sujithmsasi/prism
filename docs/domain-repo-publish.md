# Publish to domain repo (D86, D87)

PRISM is the pipeline studio. When an object's spec is published, a person can press **Publish to domain repo** on the object page: PRISM renders the spec, a job config pinned to a LUMEN release and a CloudFormation template, and opens a pull request in the domain's GitHub repository. While it is open, a GitHub Actions workflow with no AWS access checks it (D87). After the domain team merges it, the repository deploys the job to AWS, through an AWS CodePipeline on the base branch (the default, D87) or a GitHub Actions workflow, and LUMEN runs it. PRISM never deploys, runs or schedules anything in AWS, and gets nothing back from LUMEN (D83). The object page shows the pull request and its checks and, once merged, the deploy: the GitHub Actions deploy run, or "deploys in CodePipeline", since CodePipeline reports nothing to GitHub.

This is the "domain PRs" step of `docs/aws-integration.md` (D83), with the repository links of D84, built for the end-to-end demo.

## The flow

```mermaid
sequenceDiagram
  actor Eng as Data engineer
  participant P as PRISM
  participant G as Domain repo (GitHub)
  participant A as GitHub Actions (PR checks)
  participant CP as AWS CodePipeline (domain account)
  participant AWS as AWS (domain account)
  Eng->>P: Publish spec v3 (approve, publish, D11)
  Eng->>P: Publish to domain repo
  P->>G: read base branch tree, compare files
  P->>G: commit on prism/<domain>/<system>/<object>-v3, open PR
  G->>A: pull request runs prism-checks.yml (no AWS access)
  A-->>G: check: digests, prism.lock, cfn-lint, LUMEN data tests; iris-evidence/v1 artifact
  P-->>Eng: PR #12 open, checks passed
  G->>G: review by the domain team, merge
  G->>CP: push to main starts the pipeline (CodeStar connection)
  CP->>AWS: CodeBuild runs prism/deploy/buildspec.yml: s3 sync, cloudformation deploy per job
  AWS->>AWS: Glue job or Lambda runs LUMEN with the job config
  P->>G: read PR state
  P-->>Eng: Merged, deploys in CodePipeline
```

## Repository links live on the domain

A domain links one or more GitHub repositories (`repositories` in the domain spec, D84), edited in **New domain** (the Repositories step) and **Edit domain**. Each link has:

| Field | Default | Meaning |
| --- | --- | --- |
| `name` | `default` | Short name, unique in the domain |
| `repo` | | `owner/name`, or the repository's URL (kept as `owner/name`); it must exist, since PRISM only opens pull requests |
| `default` | first link | Takes every object whose source system no other link lists; exactly one link is the default |
| `systems` | none | Source systems whose objects publish to this link; a system belongs to at most one link |
| `base_branch` | `main` | Pull requests target it; the pipeline or deploy workflow runs on it |
| `lumen_version` | `0.1.0` | The LUMEN release every job published through this link is pinned to |
| `root` | `prism` | The folder PRISM owns in the repository (D83) |
| `spec_path`, `job_path`, `infra_path` | see below | Paths inside `root`; `{domain}`, `{system}`, `{object}` are filled in, `{object}` is required |
| `iac` | `cloudformation` | The template renderer; Terraform or LUMEN's CDK building block can be added as other renderers |
| `glue_version` | `6.1` | For Glue jobs: objects, the split's datalake job, run groups and models. Links saved before D135 keep the version they were saved with |
| `glue_workers` | `graviton` | Worker architecture on Glue 6.0 and later: `graviton` writes `G.1X.GRAVITON`, `x86` writes `G.1X` for jobs whose native libraries have no arm64 build. Older Glue versions run x86 (D135) |
| `branch_prefix` | `prism/` | Prefix of every branch PRISM pushes (a ruleset can restrict PRISM to it) |
| `deploy` | `codepipeline` | How the repository deploys after merge: `codepipeline` (an AWS CodePipeline on the base branch runs PRISM's buildspec) or `github_actions` (a workflow with OIDC), D87 |
| `include_workflow` | true | Add the deploy files for that mode when the repository has none: the buildspec and parameter file, or the deploy workflow |
| `include_checks` | true | Add the pull request checks workflow (GitHub Actions, no AWS access) when the repository has none, and keep the check script current |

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
    ci/prism_check.py                                 # the PR check script, kept current on every publish
    deploy/buildspec.yml                              # CodePipeline mode: starter, written once
    deploy/parameters.json                            # CodePipeline mode: stack parameters, written once, filled in by the domain
    fixtures/<system>/<object>/                       # optional sample files for the data tests (the domain's own)
    specs/_run_groups/<group>.yaml                    # a published run group spec (D91)
    generated/jobs/_run_groups/<group>.json           # prism-run-group/v1: one job config per run group
    generated/cloudformation/_run_groups/<group>.yaml # one Glue job per run group
  .github/workflows/prism-checks.yml                  # PR checks: starter, written once
  .github/workflows/prism-deploy.yml                  # GitHub Actions mode: starter, written once
```

Each file in the publish dialog shows its status against the base branch: **New**, **Changed**, **Unchanged** (not written), **Repo keeps its own** (a starter file, once the repository has one) or **Not compared** (no token yet). When nothing would change, the dialog says the repository is up to date and there is no pull request to open.

Two deliberate differences from the `prism-bundle/v1` sketch in D83:

- **One job config per object, not one `jobs.json`.** Two open pull requests for different objects then never touch the same file, so they never conflict.
- **`prism.lock` holds LUMEN releases only.** Spec digests are in each job config for the same reason. The lock names the domain's default release (`lumen.version`) and, under `jobs`, each job pinned to a release of its own (D96); it changes only when the default or a pin changes.

### LUMEN release per job (D96)

The repository link's LUMEN release is the domain's default. **LUMEN release** on the object page and on the run group page shows the release the job runs on and lets the person pin that job to another release (or follow the default again). Inside a run group every member runs on the group's release; a member's own job keeps its own.

```json
{"contract": "prism-lock/v1", "lumen": {"version": "0.1.1"},
 "jobs": {"prism/generated/jobs/adyen/adyen_payouts.json": {"version": "0.1.0"}}}
```

Every publish keeps the repository consistent: it writes the lock with the base branch's other pins plus the pins of the jobs it renders, and writes again, with its template, any job config it touches whose release is not the one the lock gives it. When the default changed since the base branch, that includes every PRISM job config in the repository, so the first publish after a default change moves every job that follows the default, in one pull request. The job config keeps LUMEN 0.1.0's shape (`lumen.version`, `adapter`, `entry_point`); the pin lives in the lock because LUMEN never reads the lock at run time.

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
- **Names from config**: landing and SCD2 column names travel in `settings`, so another organisation's standard needs no LUMEN change (CLAUDE.md data standards). After a name changes on Settings > Standards, `settings.earlier_columns` lists the names used before, such as `{"batch_id": ["batch_id"]}`, and LUMEN renames the column in the table it finds (D182).
- **Columns that stay in staging** (D182): a spec column with `staging_only: true` is written to staging only. PRISM refuses to publish it, or new standard names for a job already in the repository, until every job in the pull request is on LUMEN 0.4.0 (proposed) or later.
- **Change list** (D187): `datalake.change_list: true` asks LUMEN to write the change list (`docs/change-list.md`). PRISM refuses to publish it until every job in the pull request is on LUMEN 0.9.0 (proposed) or later.
- **Table format** (D198): `datalake.table_format: 3` asks LUMEN to keep the tables in Iceberg format 3 (`docs/table-format.md`). PRISM refuses to publish it until every job in the pull request is on LUMEN 0.11.0 (proposed) or later, and for a job that runs on Lambda only.
- **Engine**: chosen by the routing rules of D79 (`runtime.routing` in `config.yaml`, first match wins; default `jdbc -> glue_spark`, everything else `glue_spark` until size classes exist), or picked by the person in the publish dialog, which is recorded as the reason. The spec never names an engine. Templates exist for `glue_spark` and `lambda_pyiceberg`; `appflow` renders the flow with the split load (D112, `docs/salesforce-appflow.md`), and `json_split` renders a Lambda that splits a large JSON file before the split load (D180, `docs/json-files.md`). The preview shows the files of a JSON object, but publishing is refused until its job is on a LUMEN release that can run them. `emr_serverless_spark` (Kafka, Salesforce Pub/Sub API) `salesforce_bulk` (Salesforce Bulk API, D114) and `salesforce_rest` (Salesforce REST API, D120) render a job config but are refused at publish until their templates exist.
- **Names in AWS**: `<environment>-prism-<domain>-<system>-<object>` with `_` turned into `-`. Lambda allows 64 characters, so a Lambda job's base name is held to 48 with a short hash when cut.

### CloudFormation

One template per job. It **creates only the job** (an `AWS::Glue::Job` or an `AWS::Lambda::Function`, or for `lambda_glue_split` both plus the rules that start the Lambda, D97); buckets, roles, the warehouse and the LUMEN artefact stores are parameters, because shared infrastructure owns them (often Terraform). Every template takes the same shared parameters (one a job does not use has an empty default), so one parameter file deploys every stack in the repository (D87):

| Parameter | Used by | What the domain passes |
| --- | --- | --- |
| `Environment` | both | `dev`, `preprod`, `prod`; prefixes every name |
| `JobRoleArn` | both | The job's IAM role, scoped to the domain's data |
| `DomainArtifactUri` | both | `s3://<bucket>/<prefix>` where the deploy uploads `prism/specs` and `prism/generated` |
| `WarehouseUri` | both | The Iceberg warehouse location |
| `LumenArtifactBucket` | Glue | The bucket with LUMEN's Glue releases |
| `LumenImageUri` | Lambda | The ECR repository of LUMEN's Lambda image, without a tag |
| `ArchiveUri` | Glue (objects and run groups), Lambda staging | Optional (D93): `s3://<bucket>/<prefix>` where LUMEN moves each landing file once it is loaded; empty = files stay in landing |
| `LandingBucket` | Lambda staging (D97) | The bucket landing files arrive in, where the Lambda looks; for a job that starts when a file lands (D113), the bucket its rule watches (which must send events to EventBridge) |
| `AlertTopicArn` | Lambda staging that starts on file arrival (D113) | Optional: the SNS topic the operations team receives; failed Lambda runs and failed datalake Glue runs go there |

### Landing archive (D93)

LUMEN 0.1.1 and later move each landing file that loaded (or was skipped because the same content was already loaded) to `<ArchiveUri>/<path under landing>/<etl_business_date>/<file>`, but only when the Glue job gets `--archive_uri`. A file that failed or stopped stays in landing to be fixed and run again. LUMEN 0.1.0 ignores Glue arguments it does not know, so the templates can carry it before the domain moves to 0.1.1.

- **Templates**: every Glue template (object and run group) has a `HasArchiveUri` condition and passes `--archive_uri` as a default argument only when `ArchiveUri` is set (`Fn::If` with `AWS::NoValue`), so an empty value runs the job exactly as before. Lambda templates take the parameter and do not use it yet.
- **Not in the job config**: the location differs per domain and environment, like `WarehouseUri`, and LUMEN 0.1.0's job config model refuses unknown fields, so a job config field would stop every job pinned to 0.1.0.
- **Parameter file**: `parameters.json` has `ArchiveUri`. A domain sets its location on the repository link (**Landing archive** in New domain and Edit domain, CodePipeline links): it fills `ArchiveUri` when PRISM writes the file, and is added to a repository's file that has no `ArchiveUri` yet, in the next pull request that writes anything else (it never opens one on its own). A value already in the file, even an empty one, is never changed: per environment values belong to the domain team (`parameters-prod.json` and so on).
- **Turning it off**: the buildspec skips empty parameters, so an existing stack keeps its previous value, except `ArchiveUri`, which it always passes: clearing it takes effect. PRISM brings an unedited earlier buildspec up to date in the next pull request. With GitHub Actions, set the repository variable `ARCHIVE_URI`; the workflow always passes it.
- **Preview notes**: the publish preview says when the link sets a location that will not move files yet: the link pins LUMEN before 0.1.1, the job runs on Lambda, or the link deploys with GitHub Actions (which reads `ARCHIVE_URI`).
- **Job role**: needs `s3:PutObject` on the archive location and `s3:GetObject` and `s3:DeleteObject` on landing (LUMEN copies, checks size and ETag, then deletes). A warehouse policy already covers both when the archive is a prefix in the warehouse bucket beside the warehouse prefix.
- **Reprocess**: `--reprocess` reads landing only; copy an archived file back to landing to reprocess it.
- **Per-object deploy actions**: a CloudFormation deploy action fails on a template configuration that names a parameter the template lacks, so republish (or redeploy) objects whose templates predate D93 before setting `ArchiveUri` in a file that such an action uses. The buildspec ignores parameters a template does not have.

Every resource is tagged `prism:domain`, `prism:system`, `prism:object`, `prism:spec-version`, `lumen:version` and `lumen:adapter`.

### Lambda staging, Glue datalake (D97)

The `lambda_glue_split` adapter is for files in landing, Qlik CDC first: a Lambda loads staging, and the datalake runs on the same Lambda for a small batch or on a Glue job for a heavy one. The default routing sends `cdc` objects to it once their job is on a LUMEN release that runs it (`ADAPTER_SINCE`: LUMEN shipped it in 0.2.1; `runtime.adapter_since` overrides); until then they stay on `glue_spark` and the routing reason says why. A person can pick it at Publish for a file or CDC object.

```text
Control-M (lumen-launch) invokes the Lambda (default, D113)   or   a new file starts it (file arrival, D113)
  -> Lambda <env>-prism-<domain>-<system>-<object>: loads every waiting file in s3://<LandingBucket>/<spec location>
     into staging, or exits when there is none
       batches waiting within on_lambda_when?  yes -> datalake (and base) on the Lambda
                                               no  -> glue:StartJobRun <env>-...-datalake --step datalake
       a file over whole_run_on_glue_above_mb -> glue:StartJobRun --step all (Glue loads it end to end)
  file arrival only: every catch_up_minutes the Lambda is invoked with {"step": "catch_up"} for anything still waiting
```

The template has `Function` (LUMEN's Lambda image) and `DatalakeJob` (Glue, one run at a time); a job that starts when a file lands also has the resources under "How the Lambda starts (D113)". The job config adds:

```json
"split": {
  "staging":  {"adapter": "lambda_pyiceberg", "entry_point": "lumen.entry.lambda_handler.handler", "layers": ["staging"]},
  "datalake": {"adapter": "glue_spark", "entry_point": "lumen.entry.glue", "layers": ["datalake", "base"],
               "on_lambda_when": {"max_input_mb": 256, "max_rows_in": 2000000, "max_target_rows": 5000000}},
  "whole_run_on_glue_above_mb": 512,
  "trigger": {"start": "orchestrator", "landing": {"bucket_parameter": "LandingBucket"}}
}
```

and `deploy.datalake_job_name`. The limits come from `runtime.split` in config, else the small size class (`runtime.size_classes.small`), else the values above. `JobRoleArn` must trust both `lambda.amazonaws.com` and `glue.amazonaws.com`, read the landing bucket, and allow `glue:StartJobRun` and `glue:GetJobRuns` on the datalake job.

An object can give its datalake step its own clock (D213). `split.datalake` then has `every_minutes`, and new rows wait in staging in between. Details in `docs/live-mart.md`, "In AWS".

A `json_split` job has the same stack and `split` section, without `whole_run_on_glue_above_mb`, and a `json` section with its own settings (D180, `docs/json-files.md`, "What PRISM publishes"). Only the orchestrator starts it.

### How the Lambda starts (D113)

| Starts | Who invokes the Lambda | Template adds | Failures reach |
| --- | --- | --- | --- |
| Orchestrator (default) | Control-M through `lumen-launch`, on its schedule; the Lambda processes what is waiting or exits | nothing | Control-M's incident, like any job. A Glue run the Lambda started is covered once `lumen-launch` waits for it (LUMEN follow-up); until then its failure shows only in Glue |
| A new landing file starts it | EventBridge on S3 "Object Created" (the bucket must send events to EventBridge), plus a catch-up schedule | `FileArrivalRule` and permission (with `LandingBucket`), `CatchUpRule` and permission (unless `catch_up_minutes` is 0), `FunctionEventInvokeConfig`, `DatalakeFailureRule` (with `AlertTopicArn`) | The `AlertTopicArn` SNS topic: the Lambda's on-failure destination after two retries, and failed, timed-out or errored Glue runs |

The start mode is set per object in PRISM ("Starts" in the Domain repository panel) and reaches the domain repository with the next publish; the job config then carries:

```json
"trigger": {"start": "file_arrival", "landing": {"bucket_parameter": "LandingBucket"},
            "file_arrival": {"key": {"wildcard": "landing/<domain>/<system>/<object>/<pattern>"},
                             "bucket_parameter": "LandingBucket"},
            "catch_up_minutes": 30, "alerts": {"topic_parameter": "AlertTopicArn"}}
```

The buildspec always passes `LandingBucket` and `AlertTopicArn`, empty too, so clearing one removes the rule or the alerts; with GitHub Actions set the repository variables `LANDING_BUCKET` and `ALERT_TOPIC_ARN`. The deploy role needs EventBridge rule, Lambda permission and event invoke config rights (named in the buildspec's header). For alerts, the job role needs `sns:Publish` on the topic (the Lambda's destination uses it) and the topic policy must allow `events.amazonaws.com` to publish (the Glue failure rule). The operations team subscribes to the topic outside PRISM, by email or from its chat channel. The PR check `PRISM-DEPLOY-03` fails a parameter file that sets `LandingBucket` without `AlertTopicArn` while a job starts on file arrival.

### Database jobs (D99)

A jdbc object's job needs two things in AWS that a file job does not: a network path to the database and its credentials. Neither is a secret in the repository.

- **Job config**: a jdbc job config has `"connection": {"ref": "PRISM_APS_URL", "glue_connection": "${Environment}-aps"}`. `ref` is the source system's `connection_ref`: locally the name of the `.env` variable holding the URL, in AWS the name of the Secrets Manager secret LUMEN reads. `glue_connection` is the Glue connection the job attaches, or `null`. File and CDC job configs have no `connection` key, so they keep the shape LUMEN 0.1.0 accepts; a run group's jdbc members each carry the same block.
- **Glue connection on the repository link**: Edit domain (and New domain) shows **Glue connections** on each link, one field per database source system: `glue_connections: {aps: "${Environment}-aps"}` on the link. The connection belongs to the account the link deploys to, so it is on the link, not on the source system. `${Environment}` becomes the stack's `Environment`. Empty = no connection: the job then reaches only a database open to the internet.
- **Template**: a Glue job (object or run group) with a connection gets `Connections: {Connections: [...]}`, every database member's connection for a run group. It is not a stack parameter, because a CloudFormation deploy action refuses a parameter file naming parameters a template lacks, and one parameter file serves every stack.
- **What the domain team creates** (shared infrastructure, like buckets and roles): the Glue connection (type Network, or JDBC) in the database's VPC with a security group that has a self-referencing rule, an S3 gateway endpoint and endpoints (or a NAT gateway) for Secrets Manager, Glue and CloudWatch Logs, the secret named by `ref`, and `secretsmanager:GetSecretValue` on it for the job role.
- **Preview notes**: the publish preview names a missing Glue connection, a system without `connection_ref`, the secret the job role must read, a Lambda engine (no connection is attached to Lambda), and a LUMEN release that does not run JDBC yet (LUMEN's roadmap plans JDBC on Glue for 0.4.0).

Try the jdbc connector against a real database server first: `python -m data.synthetic.sample_db --copy-to PRISM_APS_URL` copies the synthetic APS tables to the PostgreSQL or MySQL database whose URL that variable holds, so the aps objects load from it with **Run now**.

## Run groups (D91)

"Publish to domain repo" on a run group's page opens one pull request for the whole group, on `prism/<domain>/run-groups/<group>-v<N>`. It carries the group spec, a `prism-run-group/v1` job config, one CloudFormation template and every member's spec (so the pull request holds everything LUMEN reads, even for a member never published alone), plus `prism.lock`, the check script and the starter files as for an object. Every member must resolve to the same repository link; when they do not, the dialog asks for one link. A member whose spec in the repository is another version is named in a warning, because the group's pull request moves it to the version the group was published with.

```json
{
  "contract": "prism-run-group/v1",
  "group_key": "finance_accounting.daily_small",
  "domain": "finance_accounting", "group": "daily_small",
  "spec": {"version": 1, "path": "prism/specs/_run_groups/daily_small.yaml", "digest": "sha256:60ba..."},
  "lumen": {"version": "0.1.0", "adapter": "glue_spark", "entry_point": "lumen.entry.glue"},
  "routing": {"adapter": "glue_spark", "reason": "run group: one Spark execution for every member (D80)"},
  "trigger": {"type": "schedule", "schedule": "cron(0 6 * * ? *)", "wait_limit_minutes": null},
  "execution": {"max_parallel": 4, "failure_policy": "stop_dependents", "job_fails_on": "partial",
                "member_timeout_minutes": 20, "budget": {"max_members": 40, "max_minutes": 45}},
  "members": [
    {"position": 1, "object_key": "finance_accounting.aps.paninfo", "system": "aps", "object": "paninfo",
     "connector": "jdbc", "after": [],
     "spec": {"version": 1, "path": "prism/specs/aps/paninfo.yaml", "digest": "sha256:fa75..."},
     "freshness_tier": "end_of_day"},
    {"position": 2, "object_key": "finance_accounting.aps.onetimetransaction", "...": "...", "after": ["paninfo"]}
  ],
  "settings": {"landing_columns": {"...": "..."}, "scd2": {"...": "..."}},
  "resources": {"worker_type": "G.1X", "workers": 2, "timeout_minutes": 90},
  "deploy": {"iac": "cloudformation", "template": "prism/generated/cloudformation/_run_groups/daily_small.yaml",
             "stack": "prism-finance-accounting-rungroup-daily-small", "resource_name": "prism-finance-accounting-rungroup-daily-small"},
  "schedule": {"orchestrator": "external", "trigger": "schedule"},
  "published": {"spec_version": 1, "by": "Data engineer", "at": "2026-12-05T06:00:00+00:00"}
}
```

- **Members** are listed in run order (dependencies first, then the order the person chose). `after` names other members by object name; a member starts only when those succeeded. Each member names its spec by path and digest, exactly as an object's job config does, so LUMEN checks every digest before it starts.
- **Execution**: `max_parallel` members at once; `failure_policy` `continue` (others go on), `stop_dependents` (only members waiting on a failed one are skipped) or `stop_all` (nothing new starts after a failure); `job_fails_on` says whether a `partial` result already fails the Glue run (`partial`) or only an all-failed one does (`failed`); each member has its own timeout, and the budget is the expected size and duration.
- **The template** creates one `AWS::Glue::Job` named `<env>-prism-<domain>-rungroup-<group>`, with the same six parameters as every other template, `MaxConcurrentRuns: 1` (two executions of the same members must never write at once), two G.1X workers up to four members at once and one more per two after that (at most ten), and a timeout of twice the budget's minutes (30 to 2,880). It is tagged `prism:run-group` and `prism:members` beside the usual tags.
- **Deploy**: the buildspec and the deploy workflow deploy every job config whose contract is `prism-job/v1` or `prism-run-group/v1`. A repository bootstrapped before run groups has a copy that deploys only `prism-job/v1`: when PRISM's earlier copy is unedited (same content), the group's pull request updates it and says so; when the domain edited it, PRISM leaves it alone and warns that it must deploy `prism-run-group/v1` too.
- **Checks**: `prism_check.py` checks each group as it checks an object: the group spec's digest (PRISM-BUNDLE-01), every member's spec digest (PRISM-GROUP-01), the LUMEN pin (PRISM-BUNDLE-02), and the template with cfn-lint (PRISM-BUNDLE-03). Every failed check carries a note with the cause and the fix (D92).
- **Shared spec files (D92)**: a member's spec file is named by digest in its group's job config and, when it has one, its own job config. Publishing the object updates the group job configs in the repository that list it (only that member's version and digest change); publishing the group renders the members' own job configs and templates again on the engine they already use. Both land in the same pull request, so `member_specs` and `spec_digest` stay green and LUMEN never meets a stale digest.
- **Running it**: the group's members leave their own schedules while they are in the group (D80). How LUMEN runs a group, and the group run record it writes, are in the LUMEN handoff brief.

## Models (D129)

A published base or master model (D50, D115) is one job of its own, published from the model page (Review and
publish step, **Domain repository** panel), the same way as an object:

- **Files**: the model spec at `prism/specs/_models/<model>.yaml`, a `prism-model/v1` job config at
  `prism/generated/jobs/_models/<model>.json`, and on Glue one Glue job template at
  `prism/generated/cloudformation/_models/<model>.yaml`, plus `prism.lock`, the checks and the deploy files. Branch
  `prism/<domain>/models/<model>-v<N>`. Each model publish in PRISM is a new version (`spec_version` + 1).
- **Repository**: the link picked in the dialog, else the domain's default link, else the one link the model's
  input objects go to.
- **Runner** (a runtime setting, never in the spec, D103): `glue_spark` (default) or `emr_serverless_spark`.
  EMR Serverless creates no stack: `lumen-launch` starts a job run on the domain's application (`EmrApplicationId`,
  `EmrJobRoleArn`, owned by shared infrastructure), and the deploy files upload the job config and skip it. With no
  runner picked, a model already in the repository keeps the runner its job config names.
- **Athena steps**: steps with `compute: athena` become an Athena phase before the Spark phase (`phases` in the job
  config, D103). The workgroup and scratch database parameters (`AthenaWorkGroup`, `ScratchDatabase`, `ScratchUri`)
  are named but not yet in the shared stack parameters; the preview says so.
- **Job config**: the spec by contract name (`prism-model-spec/v1`), path and digest, LUMEN release and runner, the target table and key, each input with
  the table LUMEN reads (`datalake.<table>` for objects, `<layer>.<model>` for models) and how (`current`, `history`),
  the build mode and step types, the declared load (or `rebuild`), parameters, the capability ids the
  model needs (`requires`, for D90's gate), the column names in `settings` and resources. `settings` holds the
  audit column names and, as in an object job config, `landing_columns` and `scd2` (columns, flags and open end),
  so LUMEN reads an object input's current rows, batch and load time by the configured names (D181).
- **Compiled Spark SQL** (D155): PRISM compiles the model with the same code Verify runs and writes the result in
  a `compiled` block, so LUMEN runs it and needs no SQL converter of its own:
  - `sql`: the whole model as one Spark SQL query (steps as common table expressions, ending with the output
    step), with each parameter written `:name`. `sql_params` lists where: `{name, start, end}`, character offsets
    into `sql` (end exclusive).
  - `inputs`: each input alias with its `filter` as a Spark SQL condition, or null, and `filter_params`.
  - `rules`: each active business rule (`tests.business`, status `active`) by name, as a Spark SQL condition that
    every output row must meet, and `rule_params`. Rules still to confirm stay in the spec and are not sent.
  - `params`: the type of every parameter used (`date`, `string`, `integer`, `decimal`, `boolean`).
  - **Binding parameters.** Spark 4.1 with Iceberg's SQL extensions leaves named arguments
    (`spark.sql(text, args=...)`) unbound, so the runner writes each value into the text as a typed literal at
    its marked place, last place first: `DATE 'YYYY-MM-DD'`, `TRUE`/`FALSE`, an integer as digits, a decimal
    with the `BD` suffix (`10.50BD`), a string in single quotes with `\` and `'` escaped by a backslash, and
    `CAST(NULL AS <type>)` for no value. Nothing else in the text changes. PRISM's Spark engine binds the same way
    (`model_steps.bind_spark`), so LUMEN can copy it.
  - `steps`: the step names in the order they run (empty for `sql` and `mapping` models).
  - `stages` (D156): the model cut into stages, run in order. Each stage has `name` (its temporary view name; the
    last stage is the output), `steps`, `sql` (one Spark SQL query with no WITH: its steps are nested subqueries,
    with hints such as `/*+ BROADCAST(p), REPARTITION(8, merchant_account) */` written in), `sql_params` (bound as
    above), `keep` (`none`, `cache`, `persist`, `checkpoint`, `table`), `storage` (for `persist`: `memory`,
    `memory_and_disk` or `disk`; else null) and `release` (earlier kept stages to let go once this stage's rows
    are worked out: right after a `checkpoint` or `table` stage, else after the output is written). The runner:
    `df = spark.sql(bound stage sql)`; keep it (`cache()`, `persist(level)`, `localCheckpoint()`, or write a work
    table and read it back); `df.createOrReplaceTempView(name)`; then release. A `sql` or `mapping` model is one
    stage named after the model. Stage SQL has no WITH because Spark 4.1 fails when one query reads two DataFrame
    views built from WITH queries and one reads the other.
  - `dialect`: `spark`; `digest`: `sha256:` and the SHA-256 of the block's canonical JSON (keys sorted, no spaces,
    UTF-8, `digest` left out). The pull request check `compiled_sql` (PRISM-MODEL-01) recomputes it.
  - `changed_rows` (D192): only for a model that builds its changed rows, what the runner needs for it
    (`docs/changed-rows.md`).
  - Steps marked `compute: athena` stay out of `sql`: the Spark query reads them by name, as the scratch tables the
    Athena phase writes. A model whose SQL cannot be converted is refused at this step, with the reason.
- **Parameters**: each declared parameter with a default becomes a `--param_<name>` default argument on the Glue
  job, holding the default as text (`true`/`false` for booleans), so a scheduler can override it per run. A
  parameter with no default gets no argument, and the preview says the scheduler must pass it. The built-ins
  (`business_date`, `run_id`, `is_month_end`) are set by LUMEN; `--business_date` overrides `business_date`.
- **LUMEN release**: the domain's default, or the model's own pin (**LUMEN release**, Change), kept in
  `warehouse/_prism/lumen_pins/<domain>.json` under `models` and in `prism.lock` (D96). LUMEN 0.3.0 is the first release
  planned with the model runner (D155; `runtime.model_runner_since` in `config.yaml` overrides it), and the preview
  warns when the job is pinned to an older release.
- **Checks**: `prism_check.py` checks a model's spec digest, compiled SQL digest, LUMEN pin and template (not applicable on EMR
  Serverless). The preview lists input objects not yet published to the same repository.

## What PRISM expects from LUMEN

To hand to the LUMEN project. These names are the contract; changing one is a new major version of `prism-job/v1`.

| Artefact | Where | Notes |
| --- | --- | --- |
| Glue entry script | `s3://<LumenArtifactBucket>/lumen/<version>/glue/lumen_glue_entry.py` | Reads `--job_config_uri`, `--environment`, `--warehouse_uri`, `--business_date` (optional, default today UTC) |
| Database credentials (D99) | Secrets Manager secret named by the job config's `connection.ref` | Proposed format: the RDS secret JSON (`engine`, `host`, `port`, `dbname`, `username`, `password`); the network path comes from the Glue connection the template attaches |
| Glue wheel | `s3://<LumenArtifactBucket>/lumen/<version>/glue/lumen-<version>-py3-none-any.whl` | Installed with `--additional-python-modules`; Iceberg through `--datalake-formats iceberg` |
| Lambda image | `<LumenImageUri>:<version>` in ECR | Handler `lumen.entry.lambda_handler.handler`; env `PRISM_JOB_CONFIG_URI`, `LUMEN_ENVIRONMENT`, `LUMEN_WAREHOUSE_URI`; event `{"business_date": "YYYY-MM-DD"}` (optional) |
| Lambda staging (D97) | Same image, `lambda_glue_split` jobs | Also env `LUMEN_LANDING_BUCKET`, `LUMEN_ARCHIVE_URI`, `LUMEN_DATALAKE_JOB_NAME`; events: an S3 "Object Created" event from EventBridge, `{"step": "catch_up"}`, or an orchestrator's `{"business_date": ...}`; reads the job config's `split` section. The Glue job takes `--step datalake` or `--step all` and `--landing_bucket` |

| Capability manifest (D90) | `s3://<LumenArtifactBucket>/lumen/<version>/lumen-release.json`, an index at `lumen/index.json`, and a copy in the wheel at `lumen/_release/lumen-release.json` | `lumen-release/v1`: what the release can run and the options of each runner, source type and load pattern; PRISM checks specs against it at Publish (`docs/lumen-capability-catalogue.md`) |
| Check module | `python -m lumen.check --job-config <path> --spec <path> --fixtures <dir> --json` in the pinned release | For the pull request checks: validates the spec against LUMEN's spec model, runs its data tests on the fixture files, prints `{"tests": [{"name", "state", "expected", "actual"}]}` (states `passed`, `failed`, `not_applicable`, `deferred`) and exits 1 when a test failed; no AWS access |

At run time LUMEN: reads the job config; resolves `spec.path` against the same `DomainArtifactUri`; checks `spec.digest`; refuses a `contract` major it does not know; loads the object with the load pattern the spec implies (file, CDC, JDBC, SCD2 datalake, optional base) using the names in `settings`; and writes its own run state where the control service decides (D83). Nothing comes back to PRISM.

### History, keys and code lists in a model's job (D219)
A `prism-model/v1` job has these fields only when the model uses them. They need `spec_field:model_history`. No LUMEN release has run
them yet. The names of the history columns, the flags and the open end are in `settings.scd2`.

| Field | What LUMEN does |
| --- | --- |
| `inputs[].rows: latest`, also in `day_check.inputs` | Look at the table. If it has the property `prism.versions`, give the job only the latest rows. Leave out the history columns, and the columns that `prism.version-number` and `prism.left-columns` name. If it does not have the property, give all rows |
| `inputs[].read: history` of a model | Give every version, with the history columns |
| `compiled.history` | Write versions. `starts`: `run`, or the column with the start. `not_for`: a change only in these columns starts no version. `new_logic`: what to do when `properties.logic` is not the value in the table: `correct` the latest versions, or `new_version` for each row that differs. `end_missing_keys`: end the versions of keys that did not come. `split_by`: the column that splits the table. `shortest_ms`: the shortest time that a version lasts. `version_number`: the column with the number of a version, and its SQL. `properties`: what the table says after the run |
| `compiled.keys` | Write `value` into the property `property` with the rows. For each link in `same_as_before`: if the table has this column, and its entry in the property is another one, stop before the write. A table with history keeps the entries `<column>=link-…` of links that the model no longer has. Without `compiled.keys`, take the property away |
| `compiled.checks` | Run each `sql` before the write. It gives one row with `failed_rows`. If it is not 0, stop (`on_failure: fail`) or warn (`warn`). `examples` gives values for the message |
| `compiled.checks[].tables` | Views for the check, beside `__out`, the rows of the run. `rows`: `latest`, or `all` versions. Leave the check out when the table is not there yet, or does not have the `columns`. When a column has another type, `other_types` says `skip` the check, or `fail` the run |
| `code_lists` | Nothing. It says which lists are in the SQL, for people and for PRISM |
| `day_check.table_rows: latest` | Compare only the latest rows of the table |

## The domain repository: deploy with AWS CodePipeline (default)

Many organisations already deploy through AWS CodePipeline connected to GitHub (a CodeStar connection), so this is the default deploy mode. PRISM adds two starter files, only when the repository has none, and never changes them after:

- **`prism/deploy/buildspec.yml`**: one CodeBuild step that uploads `prism/specs` and `prism/generated` to `DomainArtifactUri`, then runs `aws cloudformation deploy` for every job config (no change set is a no-op). A new object therefore needs no change to the pipeline. It stops before deploying anything when `JobRoleArn`, `DomainArtifactUri` or `WarehouseUri` is empty.
- **`prism/deploy/parameters.json`**: the stack parameters, in CodePipeline's template configuration format (`{"Parameters": {...}, "Tags": {...}}`), so the same file serves the buildspec and a CloudFormation deploy action. The domain team fills in the empty values once in a pull request; for another environment, copy it (for example `parameters-prod.json`) and set `PRISM_PARAMETERS_FILE` on that stage's CodeBuild action.

Pipeline setup, once per domain repository (no OIDC, no GitHub secrets):

1. **Source stage**: GitHub (via the existing CodeStar connection), the domain repository, branch `main` (the link's `base_branch`), output format "CodePipeline default". Trigger on push to that branch; a file path filter of `prism/**` keeps unrelated commits from deploying.
2. **Deploy stage**, either:
   - **one CodeBuild action (recommended)**: a CodeBuild project with buildspec `prism/deploy/buildspec.yml` and the source artefact as input. Its service role needs: `s3:PutObject`, `s3:DeleteObject` and `s3:ListBucket` on the artefact prefix; CloudFormation create, update and describe on stacks named `<environment>-prism-*`; `glue:*Job*` and `lambda:*Function*` on `*-prism-*`; and `iam:PassRole` on the job role (CloudFormation then creates the jobs as that CodeBuild role, or pass a CloudFormation service role in the buildspec if the organisation requires one); or
   - **one CloudFormation deploy action per object**, if the organisation wants each stack visible in the pipeline: action mode "Create or update a stack", template `SourceArtifact::prism/generated/cloudformation/<system>/<object>.yaml`, template configuration `SourceArtifact::prism/deploy/parameters.json`, stack name `<environment>-prism-<domain>-<system>-<object>`, no capabilities (the templates create no IAM). Add an S3 deploy action (extract, to the artefact bucket and prefix) before them so the job configs reach `DomainArtifactUri`. Every PRISM pull request lists the action values for its object, ready to paste; the cost is a pipeline edit for each new object.
3. **Later stages**: preprod and prod copies of the deploy stage with their own parameter file, behind a manual approval or IRIS's decision (D82, D83).
4. The job role (Glue and Lambda trust), with read on the artefact prefix and LUMEN's artefacts and read/write on the warehouse and the domain's Glue Data Catalog database.

To start a job after the deploy, use the console or `aws glue start-job-run --job-name <environment>-prism-<domain>-<system>-<object>` until Control-M takes over (D83). CodePipeline reports nothing back to GitHub and PRISM reads nothing from AWS, so the object page shows "Merged · deploys in CodePipeline" and the pipeline itself shows the deploy.

## The domain repository: deploy with GitHub Actions and OIDC

For a link whose `deploy` is `github_actions`. The starter workflow (`.github/workflows/prism-deploy.yml`) runs on every push to the base branch and on demand. It assumes an AWS role through GitHub's OIDC provider, uploads `prism/specs` and `prism/generated` to `DOMAIN_ARTIFACT_URI`, then runs `aws cloudformation deploy` for every job config (no change set is a no-op). Run it by hand with `run_object` set to `<system>/<object>` to start that job after the deploy (`aws glue start-job-run` or an asynchronous `aws lambda invoke`), with an optional business date. Control-M takes over starting jobs later (D83).

Everything about the account comes from repository variables, never from PRISM: `AWS_REGION`, `AWS_DEPLOY_ROLE_ARN`, `PRISM_ENVIRONMENT`, `DOMAIN_ARTIFACT_URI`, `JOB_ROLE_ARN`, `WAREHOUSE_URI`, `LUMEN_ARTIFACT_BUCKET`, `LUMEN_IMAGE_URI`, and optionally `ARCHIVE_URI` (D93).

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

## Pull request checks (D87)

With `include_checks` on (the default, in either deploy mode), PRISM adds `.github/workflows/prism-checks.yml` once and keeps `prism/ci/prism_check.py` current on every publish. The workflow runs on every pull request that touches `prism/`, with `contents: read` only and **no AWS access**, and becomes a check on the pull request (a branch protection rule can require it). For each job config the script checks:

| Check | Control | Passes when |
| --- | --- | --- |
| `spec_digest` | `PRISM-BUNDLE-01` | The spec file exists, matches the job config's digest (nobody edited it outside PRISM) and names the same domain, object and version |
| `lumen_pin` | `PRISM-BUNDLE-02` | The job config's LUMEN release is the one `prism.lock` gives it (its own pin under `jobs`, else the default), and its template deploys that release (D96) |
| `template_matches_job` | `PRISM-BUNDLE-03` | The template exists and was rendered for this job config and spec digest |
| `compiled_sql` | `PRISM-MODEL-01` | Model job configs only: the `compiled` block is there and matches its digest (D155); a model published by an older PRISM fails until it is published again |
| `day_check_sql` | `PRISM-CHECK-01` | Only with a `day_check` block, also in a run group: each block matches its digest (D210) |
| `column_settings` | `PRISM-MODEL-02` | Model job configs that read an object: `settings` names `landing_columns` and `scd2` (D181); a model published by an older PRISM fails until it is published again |
| `cfn_lint` | `PRISM-IAC-01` | cfn-lint reports no errors (warnings do not fail) |
| `data_tests.<test>` | `PRISM-DATA-01` | LUMEN's `lumen.check`, at the pinned release, passes the spec's data tests on `prism/fixtures/<system>/<object>/` |

For each stack parameter file in `prism/deploy/` (`*.json` with a `Parameters` object):

| Check | Control | Passes when |
| --- | --- | --- |
| `archive_uri` | `PRISM-DEPLOY-01` | `ArchiveUri` is an `s3://` location outside `WarehouseUri` (D93); empty or missing is `not_applicable` |

The data tests need LUMEN: set the repository secret `LUMEN_PIP_INDEX_URL` (a pip index, with its token, that serves LUMEN and its dependencies, such as CodeArtifact with a PyPI upstream; only that index is used, so a public package with the same name cannot be picked up) and, if the package is not called `lumen`, the variable `LUMEN_PACKAGE`. Without them, or before LUMEN ships `lumen.check`, the data tests are reported as `deferred` to preprod, and so are a pinned job's tests when the workflow installed another release (it installs the default); with no fixture files they are `not_applicable`. Each result is an `iris-evidence/v1` `check.result` event (`docs/release-governance.md`), written to the job summary and to the `iris-evidence` artifact as JSON lines, ready for IRIS to collect; no data rows go into evidence.

## GitHub access

For the demo, PRISM uses a fine-grained personal access token from the person who publishes, with Contents and Pull requests (read and write) on the domain repositories, plus Workflows while a starter workflow (checks or deploy) is added. The pull request and commit are then the person's own, and GitHub refuses their own approval. The commit message carries `Published-by:` with the PRISM user's name. D83's GitHub App (user access tokens per person, installation token with a `Proposed-by:` trailer for agents) replaces the token later behind the same client (`prism/core/github_client.py`, standard library only, no new dependency).

PRISM keeps a record of every pull request it opened in `warehouse/_prism/domain_publish/<domain>/<object>.json` and reads the state back on the object page: open (with its checks), merged (with the deploy run's check results on the merge commit) or closed. In CodePipeline mode a merged pull request shows "deploys in CodePipeline" instead of a deploy run. The page polls every 30 seconds while a pull request is open or a deploy runs. A newer live spec version than the one in the repository is flagged, with Publish again.

### When GitHub refuses (D89)

- **404 on the commit, with a workflow file in it** (`.github/workflows/prism-checks.yml` or `prism-deploy.yml`, added once per repository): a classic token needs the `workflow` scope as well as `repo`, a fine-grained token Workflows: Read and write. GitHub says only 404. PRISM reads a classic token's scopes from GitHub's `X-OAuth-Scopes` header and names the missing one in the error, warns in the Publish dialog before the commit, and fails Test's `workflow` step. Or turn off the checks and deploy workflow on the link.
- **404 on a write** (`POST .../git/trees`, `.../git/refs`, `.../pulls`) after the files showed as New or Changed: the token can read the repository but not write to it. Add the repository to the fine-grained token's Repository access with Contents and Pull requests set to Read and write (Workflows too while a starter workflow is added), or use a classic token with `repo`. `/repos/<owner>/<repo>/...` in the message is GitHub's API path, not the repository's name. The repository link's Test tries a write, so it catches this before Publish.
- **Empty repository**: GitHub's Git Data API refuses a repository with no commits. The Publish dialog says so and offers Create first commit (a `README.md` on the base branch).
- **Base branch not found**: the message lists the repository's branches; change the base branch with Edit domain.
- Every GitHub call is in the app log (`prism.github`, DEBUG for each call, WARNING with GitHub's message and the permission it asked for when one fails). Open App logs, or follow "view in App logs" under the error.

## Demo runbook

1. Create the domain repository on GitHub (private, with a README).
2. In PRISM, Settings > Domain repositories: paste the token.
3. On the domain page, Edit domain > Link a repository: `owner/name`, LUMEN release; Test; Save.
4. On an object page: Publish to domain repo; check the files; Open pull request. The PRISM checks run on it.
5. Fill in `prism/deploy/parameters.json` (in the same pull request or the next one); create the CodePipeline once (source on `main`, one CodeBuild action with `prism/deploy/buildspec.yml`).
6. Review and merge the PR; the pipeline deploys the stack. The object page shows Merged · deploys in CodePipeline.
7. Start the Glue job from the console or the CLI (needs LUMEN's artefacts for the pinned version).

## Open

- AWS account and region for the demo, the CodePipeline and CodeBuild project, and the job role (the OIDC provider and deploy role only for `github_actions` links).
- LUMEN's `lumen.check` module and a pip index that serves LUMEN to the pull request checks.
- LUMEN's first release with the Glue entry point and the artefact names above.
- Per-object job configs versus D83's single `jobs.json` (chosen here to avoid conflicts); LUMEN's CDK building block can read either.
- A template for `emr_serverless_spark` (AppFlow's came with D112); deploying only changed stacks once domains have many jobs.
- Renaming a source system does not yet rename it in repository links' `systems`; its objects fall back to the default link.
