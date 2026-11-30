# From a published spec to production pipelines

Status: proposal, for review. No code in this change. Decision record: D47 in `docs/decisions.md`.

## The short answer

Do not generate a Glue job per object. Build **one generic Spark runner** that reads a versioned spec at run time, and deploy that runner (plus its orchestration and permissions) once per environment with CDK and CodePipeline. After that, onboarding an object is a reviewed spec change, not a code deployment:

- **Code is deployed** (runner, state machine, IAM, catalog databases): the traditional route, CDK → CloudFormation → CodePipeline, a few times a month.
- **Specs are released** (one YAML per object): pull request → CI validates and renders a plan → merge publishes the spec to dev → promotion to test and prod is an approval, not a rebuild. Minutes, many times a day.

Keep code generation for **review, not for running**: CI renders what a spec will do (table DDL, column diff, the SQL of the base MERGE, tests) as a comment on the pull request, the way `terraform plan` shows a change before it applies. Reviewers see generated code; production runs the tested runner.

## Where we are today

| Step | Today (local) |
| --- | --- |
| Onboard and draft | UI wizard, rule-based or AI draft (D29) |
| Approve, publish | Local store under `warehouse/_prism/` (D27); `local_git` and `github_pr` modes are planned in `docs/plan.md` |
| Run | PyIceberg engine with a SQLite catalog behind the `Engine` protocol (`prism/engine/base.py`, D19); models on DuckDB |
| Production | Nothing yet |

The `Engine` protocol is the seam this plan builds on: a Spark engine implements the same five methods, so core, the spec and the UI do not change.

## Two routes

### Route A: traditional (generate code per object)

```
publish → render a PySpark/Glue script per object from Jinja templates
        → open a PR with spec + generated code → CI (lint, unit tests)
        → merge → CodePipeline → CDK/CloudFormation creates one Glue job,
          trigger and IAM grants per object → Glue runs the object
```

What it is good at: every running artifact is a file someone can read in Git; it matches what most platform teams already know; each job can be tuned on its own.

What it costs:
- **Many artifacts.** Dozens to hundreds of objects become as many scripts, jobs, triggers and CloudFormation resources. A template fix means regenerating and redeploying every object, and drift appears when someone hand-edits a generated script (CLAUDE.md forbids it, but production pressure finds a way).
- **Slow onboarding.** Every new object is a full pipeline run with an infrastructure change. CloudFormation stacks also have resource limits (500 per stack), so you end up splitting stacks.
- **Two sources of truth.** The spec says one thing and the generated code may say another after a template change that was not rolled out everywhere.
- **Cost of small jobs.** One Glue job per object per run pays the start-up and the minimum billing each time, even for a file of a few hundred rows.

### Route B: metadata-driven (one runner reads specs)

```
publish → PR with the spec only → CI validates, dry-runs on synthetic data, posts the rendered plan
        → merge → spec bundle copied to the dev spec registry (S3, versioned) → active
        → file lands / schedule fires → Step Functions → generic runner (Glue or EMR Serverless)
          loads spec version N for the object → landing → staging → datalake → base on Iceberg
```

What it is good at:
- **Onboarding needs no deployment.** A merged spec is live in dev within minutes.
- **One artifact to test.** The runner is tested once, against every spec in the repo, on every change. A fix reaches every object at once, and the version of the runner that loaded each batch is recorded.
- **The spec stays the single source of truth**, which is the point of PRISM.
- **Cheaper at scale.** One runner invocation can process many small objects in a single Spark session (see Cost).

What it costs:
- A bug in the runner affects every object, so the runner needs a strong test suite and staged rollout (dev → test → prod, with a canary set of objects).
- Per-object tuning lives in the spec (`engine:` hints such as worker size), which the spec model must allow.
- Reviewers read YAML and a rendered plan rather than a script. The plan comment closes most of that gap.

### Side by side

| | A: code per object | B: generic runner (recommended) |
| --- | --- | --- |
| New object reaches dev | PR + infra deploy, 20–40 min | PR merge, a few minutes |
| Artifacts per object | script, job, trigger, IAM, stack resources | one YAML |
| Template or bug fix | regenerate and redeploy every object | one runner release |
| Drift risk | generated code vs spec | none: the runner reads the spec |
| Review | read generated code | read the spec and the rendered plan |
| Blast radius of a bug | one object | every object, so canary and staged rollout |
| Small-file cost | one job start per object | many objects per job run |
| Fits PRISM's goal (declarative, spec is truth) | partly | fully |

## Recommended architecture

```mermaid
flowchart LR
  subgraph GitHub
    UI[PRISM UI: Approve] -->|opens PR| PR[Spec PR]
    PR --> GA[GitHub Actions: validate, dry run, plan comment]
    GA -->|review + merge| MAIN[main]
  end
  subgraph Tooling account
    CP[CodePipeline]
  end
  MAIN -->|runner/infra change| CP
  MAIN -->|spec change| REL[Spec release job]
  CP -->|CDK deploy| DEV & TEST & PROD
  REL -->|bundle vN| REG[(Spec registry: S3 versioned + active pointer)]
  subgraph DEV[Each environment account: dev, test, prod]
    LAND[(S3 landing)] -->|EventBridge| SFN[Step Functions]
    SCHED[EventBridge Scheduler] --> SFN
    SFN --> RUN[Generic runner: Glue or EMR Serverless]
    REG --> RUN
    RUN --> ICE[(Iceberg on S3 + Glue Data Catalog)]
    RUN --> META[(Run ledger: DynamoDB or RDS)]
  end
```

### Components

| Component | Choice | Notes |
| --- | --- | --- |
| Spec registry | S3 prefix per environment, bucket versioning on: `specs/<domain>/<object>/v<N>.yaml` plus `active.json` per object | `active.json` is the switch the runner reads. Promotion and rollback only rewrite it. The metadata database (plan) mirrors it for the UI. |
| Runner | One PySpark entry point, `python -m prism.runner --object <domain>.<object> [--objects ...] --spec-version active` | Packaged as a wheel of `prism` plus a thin entry script. It calls the same core as the CLI, with a `SparkIcebergEngine` implementing the `Engine` protocol. |
| Compute | AWS Glue for the first release; EMR Serverless when we need a newer Spark or a custom image | Check the Spark version each service offers at build time. SDP needs Spark 4.1; if the managed service is on an older Spark, the runner uses plain PySpark DataFrames and `MERGE INTO` for all layers, which runs on Spark 3.5 and 4.x. The spec does not change either way (CLAUDE.md engine rule; record the choice as a decision). |
| Tables | Iceberg on S3, Glue Data Catalog, merge-on-read | Databases per layer and environment: `staging`, `datalake`, `base`. Iceberg snapshots give time travel and rollback. Amazon S3 Tables is an option to compare later (managed compaction). |
| Orchestration | Step Functions (Standard) | Per batch: check landing → run → record result → notify. Retries and failure branches are in the state machine, not in code. MWAA (managed Airflow) only if the organisation already runs it: it has a fixed monthly cost and more to operate. |
| Triggers | S3 → EventBridge for file sources; EventBridge Scheduler for `jdbc` and `freshness_tier` schedules | The rule targets one state machine; the input names the object. No per-object job, only per-object event rules or one rule with a lookup. |
| Run ledger | DynamoDB (serverless) or the plan's Postgres on RDS | Replaces the JSON files under `warehouse/_prism/` (D20). The UI reads runs from the API, never from AWS directly. |
| Infra as code | CDK in Python, synthesised to CloudFormation | One stack set: registry, runner job, state machine, catalog databases, IAM, alarms. Objects are not CloudFormation resources. |
| Deploy pipeline | CodePipeline in a tooling account, source from GitHub through a CodeConnections connection | Stages: build and test → deploy dev → integration test → manual approval → deploy test → manual approval → deploy prod. |
| PR checks | GitHub Actions | `make test`, spec validation, dry run on synthetic data with the local engine, plan comment. No AWS credentials needed for these. |

### What the runner does for one object

1. Read `active.json` and the spec version it points to; refuse to run if the spec does not validate against the runner's spec model (`spec_version` compatibility check).
2. List new files in landing that the ledger has not loaded (file hash), exactly as the local engine does today.
3. Staging, datalake and base steps through the `Engine` protocol, with the same checks and the same stop-the-load rules (D21, D30).
4. Write the ledger record: runner version, spec version, batch ids, counts, test results.
5. Emit a metric and an event for alarms and the UI.

## The rendered plan: "generated code" without deploying it

CI runs `python -m prism plan <changed specs>` and posts the result on the PR:

- the spec diff and its label, compatible or breaking (`docs/plan.md`, "Changes to existing specs")
- Iceberg DDL for new tables, and `ALTER TABLE` for new columns
- the base MERGE statement the runner will execute
- the tests that will run, and the result of a dry run on synthetic data
- the lineage the change touches (models that read this object)

A breaking change makes the check fail until a reviewer from the domain's code owners adds an explicit label (`breaking-approved`), mirroring the extra confirmation the editor asks for.

## Environments and promotion

| Environment | Account | What is deployed | How a spec gets there |
| --- | --- | --- | --- |
| dev | dev account | every runner build from `main` | automatically on merge |
| test | test account | runner release candidates | "Promote to test" in the UI or a workflow run, which copies `vN` and flips `active.json` |
| prod | prod account | approved runner releases | "Promote to prod", needs an approval from the domain owner (GitHub environment protection rule) |

- Spec and runner versions move independently, but the runner declares which `spec_version` values it understands, and promotion refuses a spec the target environment's runner cannot read.
- Data is never copied between environments. Test uses synthetic data or masked samples; only prod reads real files.
- Each environment has its own buckets, catalog databases and secrets, named from config (no names in the repo).

## Approvals, mapped to pull request reviews

| PRISM action | Today | Production |
| --- | --- | --- |
| Save draft | local store | metadata database (unchanged) |
| **Approve** | marks the draft approved | opens a pull request with the spec (`github_pr` mode from the plan); the draft shows the PR link and check status |
| Review | the same person | GitHub review by the domain's `CODEOWNERS` entry; branch protection needs one approval and green checks; the author cannot approve their own PR |
| **Publish** | writes `published/v<N>.yaml` | becomes **"Live in dev"**: happens automatically when the PR merges; the button turns into a status |
| Promote | n/a | **"Promote to test / prod"** buttons, each an approval-gated GitHub environment deployment; the UI shows who approved and when |

The UI never writes to S3 or calls AWS. It talks to FastAPI, FastAPI calls core, and core talks to GitHub (PRs, deployment status) and reads the registry and ledger. That keeps the CLAUDE.md rule (the web app talks only to FastAPI) and means the GitHub review is the single approval record.

## Secrets and access

- **No long-lived keys anywhere.** GitHub Actions and CodePipeline reach AWS through OIDC and assumed roles. People use SSO, as they already do for Bedrock.
- **Connection details live in Secrets Manager.** A spec's `connection_ref` (D41) is the secret's name, resolved by the runner's IAM role at run time. The spec and the repo never hold a URL or a password.
- **One role per environment for the runner**, scoped to that environment's landing, warehouse and registry prefixes and to the secrets tagged for PRISM. Lake Formation for column- or row-level grants on base tables when consumers arrive.
- **The UI's GitHub access** is a GitHub App installation token held by the API server (Secrets Manager), not a personal token.

## Rollback

| What went wrong | Rollback | Time |
| --- | --- | --- |
| A spec change is wrong | point `active.json` back to `vN-1` (UI button, logged); revert the PR afterwards so Git matches | seconds |
| A load wrote bad data | Iceberg `rollback_to_snapshot` on the affected tables, then rerun the batch (the Reprocess action already exists locally) | minutes |
| A runner release is broken | redeploy the previous runner version through CodePipeline (the job points to a versioned wheel in S3) | minutes |
| A breaking change needs a rebuild | out of scope for the prototype; the plan says so on screen. Production needs a backfill job (rebuild base from datalake), a separate decision | — |

## Cost

List prices change by region and over time, so check the AWS pricing calculator before quoting numbers; the shape of the costs matters more than the figures.

- **Glue** bills per DPU-hour with a one-minute minimum and at least two workers for a Spark job. A per-object job (Route A) pays that minimum for every object on every run. The generic runner can take a list of objects and load them in one session, so a nightly run of many small files costs one job, not one per file. Glue Flex execution is cheaper for work that can wait.
- **EMR Serverless** bills per vCPU- and GB-second actually used and can keep a pre-initialised capacity; it is often cheaper for bursts of small jobs and offers newer Spark releases. Compare both on a realistic night.
- **Step Functions Standard** bills per state transition; a run of ten states per batch is negligible next to compute.
- **MWAA** has a fixed hourly cost for the environment even when idle, which is why Step Functions is the default here.
- **S3 and the Glue Data Catalog** are small; Iceberg compaction and snapshot expiry keep storage and request costs down and should be a scheduled job from day one.
- **Bedrock** is used only while drafting specs, never at run time.

## Working from a laptop without admin rights

Nothing in this plan needs local installs beyond what already works:
- PRISM runs locally on the PyIceberg and DuckDB engines (no Java, no Docker), so specs can be drafted, tested and dry-run on the laptop.
- CDK synth, Spark tests and deployments run in GitHub Actions and CodeBuild, not on the laptop.
- For hands-on Spark, use a Glue interactive session or EMR Studio in the dev account through the browser, or CloudShell for the AWS CLI.

## Phased steps

| Phase | Outcome | Main work | Gate |
| --- | --- | --- | --- |
| 0. Demo (now) | local end-to-end demo | as built; nothing new | demo on 2026-12-01 |
| 1. Specs through GitHub | Approve opens a PR; merge publishes | `github_pr` spec store; `CODEOWNERS` per domain; GitHub Actions: `make test`, spec validation, dry run; `prism plan` and the PR comment | an object onboarded in the UI is approved by a second person in GitHub and appears as published after merge |
| 2. Spark engine | the same specs run on Spark | `SparkIcebergEngine` behind the `Engine` protocol; plain PySpark + `MERGE INTO`, SDP where the Spark version allows; the existing engine tests run against both engines | the four demo fixtures give identical base tables on both engines |
| 3. Dev environment in AWS | a merged spec loads files in dev | CDK app: registry bucket, runner job, Step Functions, EventBridge rules, catalog databases, IAM, alarms; the spec release job; runner reads `active.json`; ledger in DynamoDB or RDS | drop a synthetic file in dev landing and see base rows and a ledger entry, with no manual step |
| 4. Promotion and operations | test and prod with approvals | CodePipeline stages and manual approvals; GitHub environments for spec promotion; UI promote and rollback buttons; dashboards, alarms, compaction and snapshot expiry jobs; canary objects for runner releases | promote a spec to prod with an owner's approval and roll it back from the UI |
| 5. More sources and models | jdbc and cdc in production, models on Spark | JDBC extract through Secrets Manager; CDC apply with deletes and sequence ordering; model specs (base, master) run by the same runner after their inputs load | a model rebuilds automatically after its inputs load in dev |

Phases 1 and 2 can run in parallel. Phase 3 needs both.

## Decisions to make before phase 3

1. Glue or EMR Serverless for the first release (Spark version, cost on a realistic night). Default: Glue, unless SDP on Spark 4.1 is a must.
2. Step Functions or the organisation's existing Airflow. Default: Step Functions.
3. Ledger store: DynamoDB or Postgres on RDS. Default: Postgres, because the plan's metadata database is Postgres and the UI already needs relational queries.
4. Account layout: separate dev, test and prod accounts (recommended) or one account with prefixes.
5. Whether CodePipeline is required by the organisation or GitHub Actions can deploy too. Default: GitHub Actions for PR checks, CodePipeline for deployments.
