# PRISM, LUMEN and IRIS on AWS: how they fit together (D83)

Status: design only. Nothing here is built yet. This is the integration plan across the three repositories and the domain repositories; LUMEN's and IRIS's READMEs link here for the parts they share.

It describes a target state and a first step. **Now** is what the end-to-end demo needs (see "What we build now"). Sections marked **(future state)** (the control service with its readiness API, and running the jobs from Control-M) are the direction, to be worked out with the solution architect and the scheduling team; nothing in the first step depends on them.

## The short answer

The organisation already has the pieces this plan builds on: **each domain owns its own repository and AWS accounts** (its Glue jobs, Lambda functions and infrastructure live there), **Control-M runs the jobs**, and the solution architect is planning a **central control table** in DynamoDB for all domains.

| Part | Its job | What it never does |
| --- | --- | --- |
| **PRISM** (pipeline studio) | Onboard sources, draft and test specs, run groups and models, then **generate** the spec, the job configuration, the task registration for the control service and the Control-M job definitions, and **open a pull request in the domain's repository** | Deploy, run or schedule anything in AWS; receive anything from LUMEN |
| **Domain repository** (one per domain, owned by the domain) | Holds what PRISM generated plus the domain's own infrastructure code; its pipeline deploys to dev, preprod and prod | Copy LUMEN's code: it pins a LUMEN version |
| **LUMEN** (central library) | One versioned library with the load patterns, Iceberg MERGE, controls and the control service client, published as a pip package, a Glue-ready wheel, a Lambda container base image and infrastructure building blocks | Run as a central service |
| **Control service** (the central control table behind a web service) | Knows every task (one per target table): its cadence, freshness objective and dependencies; records runs, intervals and **completeness watermarks**; answers "are my dependencies complete and fresh enough for this interval?" | Run jobs |
| **Control-M** | Orders and runs the domain jobs, starting each when the control service says its inputs are ready, and alerts operators | Hold business logic: the jobs, LUMEN and the control service do |
| **IRIS** (release governance) | Takes over once a change has run in dev: release record, gates, approvals, and the decision the domain pipeline asks before preprod and prod | See data rows |

The flow in one line: **PRISM writes a pull request → the domain merges it → the domain pipeline deploys jobs, Control-M definitions and task registrations to dev → Control-M runs the jobs when the control service says they are ready, and LUMEN reports each run and watermark to it → IRIS gates preprod and prod.** Nothing comes back from LUMEN to PRISM.

## What we build now

The next demo is end to end with real functionality, without the future-state parts:

1. **PRISM publishes to a domain repository.** Propose generates the `prism/` folder (spec, `prism.lock`, `jobs.json`) and opens a pull request in the domain's GitHub repository through the GitHub App, as the signed-in person. The studio shows the PR's status.
2. **The domain repository deploys jobs that use LUMEN.** On merge, the domain pipeline deploys a Glue job (and a Lambda function for a small object) built from LUMEN's published artefacts at the pinned version.
3. **The job runs in AWS dev.** Started by hand or by a simple scheduled trigger in dev, it loads landing to datalake as the local engine does today, and records its run where the domain can see it (the job's own run record in S3 and CloudWatch, in the shape `control-api/v1` will take later). The control service, Control-M and readiness come later.
4. **IRIS with one deployment.** One change goes through IRIS: evidence from PRISM, the pipeline and the run, a decision before a second environment, and the change request. The ITSM tool is likely BMC Helix ITSM, which has a change REST API, to confirm; Control-M failures already raise incidents there automatically, so IRIS should be able to create and update change requests through it. Until confirmed, IRIS records the change request number entered by a person.

PRISM's local demo (local engine, Run now, local run control) stays as it is throughout.

## What changes from the earlier design

D79 to D82 (PRs 26 and 27) assumed PRISM was a control plane that deployed and ran things: PRISM triggered runs and sent run requests to LUMEN, LUMEN was a central runtime deployed as units, events came back to PRISM, which kept run control and watermarks, and Publish activated a spec in an environment after asking IRIS. The target organisation's setup (2026-12-04) works differently, and D83 replaces those parts:

| Earlier | Now (D83) |
| --- | --- |
| PRISM's Publish activates a spec in an environment (D82) | PRISM opens a pull request in the domain repository; merging and the domain pipeline put it live |
| PRISM's Approve, with core refusing the author (D82) | The pull request review, where GitHub refuses the author's own approval (the PR is opened as the person, see below); PRISM's checks run before the PR opens |
| Gated Publish asks IRIS (D82) | The domain pipeline asks IRIS before preprod and prod |
| PRISM triggers runs; Step Functions dispatches (D79) | Control-M runs the jobs from definitions PRISM generates; readiness comes from the control service |
| LUMEN is a central runtime deployed as units, with `run-request/v1` and `run-event/v1` between it and PRISM (D79, D81) | LUMEN is a library; each domain repository deploys the jobs that use it. The units of D81 (per domain, engine and size) are still the shape |
| PRISM keeps run control, SLAs and `load_state`; LUMEN is stateless (D79, D63) | The control service holds runs, intervals, watermarks and freshness; LUMEN inside each job reports to it |
| Daily business date as the unit of tracking (D63 `etl_business_date`) | Data intervals and completeness watermarks, so daily, intraday, micro-batch and streaming tasks depend on each other in one model; daily tasks still stamp `etl_business_date` |
| Run group runs tracked in PRISM's tables (D80) | A run group is one job (one Glue run for its members) in Control-M; each member is still its own task with its own run and watermark |
| Routing picks the engine per run (D79, D81) | PRISM picks the engine when it generates the job configuration, from the size class; a change of class is a new PR |
| One LUMEN runtime release pinned per unit (D81) | Each domain repository pins a LUMEN version; upgrades are pull requests |

Unchanged: the spec and its digest; author never approver (now enforced by GitHub and IRIS); one run per spec inside a group (D80); size classes and their measurement rules (D81); the `iris-evidence/v1` contract (D82); PRISM's data checks and data gates (D82), which now run before the PR opens and are reported in it. PRISM's local run control tables, local engine and Run now stay as the **local demo**, standing in for Control-M, AWS and the control service.

## The picture

The target state. For the first step, leave out the control account and Control-M: the job is started by hand or a simple trigger in dev.

```mermaid
flowchart LR
  subgraph STUDIO["Studio (PRISM)"]
    UI["PRISM studio<br/>onboard, draft, test"]
    GEN["Generator<br/>spec, jobs, tasks, Control-M"]
    UI --> GEN
  end

  subgraph GIT["GitHub"]
    DREPO["Domain repository<br/>(one per domain)"]
    LREPO["LUMEN repository"]
  end

  subgraph ART["Shared artefacts account"]
    PKG["CodeArtifact, S3, ECR<br/>LUMEN versions"]
  end

  PIPE["Domain pipeline<br/>dev, gate, preprod, gate, prod"]

  subgraph DOM["Domain account (per environment)"]
    JOBS["Glue jobs, Lambda functions,<br/>stream jobs using pinned LUMEN"]
    LAKE[("Iceberg on S3<br/>+ Glue Data Catalog")]
    JOBS --> LAKE
  end

  CTM["Control-M<br/>folders per domain"]

  subgraph CTL["Control account"]
    API["Control service API<br/>tasks, readiness, freshness"]
    TBL[("Control table<br/>DynamoDB, all domains")]
    EVB{{"Control events<br/>watermark, ready, restated, SLA"}}
    API --- TBL
    API --> EVB
  end

  subgraph GOV["Governance (IRIS)"]
    IRIS["Evidence, gates,<br/>decision API, dashboard"]
  end

  GEN -- "pull request (as the person)" --> DREPO
  LREPO -- "release" --> PKG
  DREPO -- "merge" --> PIPE
  PKG -. "pinned version" .-> PIPE
  PIPE -- "deploy jobs" --> JOBS
  PIPE -- "deploy job definitions" --> CTM
  PIPE -- "register tasks" --> API
  PIPE -- "ask before preprod and prod" --> IRIS
  EVB -- "task ready (condition)" --> CTM
  CTM -- "Job:AWS Glue / Job:AWS Lambda" --> JOBS
  JOBS -- "claim interval, report run, advance watermark" --> API
  UI -- "iris-evidence/v1" --> IRIS
  PIPE -- "iris-evidence/v1" --> IRIS
  JOBS -- "iris-evidence/v1" --> IRIS
  UI -. "optional read-only freshness" .-> API
```

## A spec change, from PRISM to production

```mermaid
sequenceDiagram
  autonumber
  actor Eng as Engineer
  actor Rev as Domain reviewer
  participant P as PRISM
  participant G as Domain repository
  participant D as Domain pipeline
  participant S as Control service
  participant C as Control-M
  participant I as IRIS

  Eng->>P: Edit spec (add column, daily T-1, complete by 07:00)
  P->>P: validate, change class, tests on fixtures, data gates
  Eng->>P: Propose
  P->>G: branch prism/finance_accounting.aps.paninfo-v8, commit, open PR as Eng
  P-->>I: change.proposed, check.result (PR link)
  G->>G: CI: regenerate and compare, lumen validate, IaC synth, Control-M build
  Rev->>G: Approve (GitHub refuses Eng's own approval)
  Rev->>G: Merge
  G->>D: pipeline starts on main
  D->>D: deploy jobs to dev with the pinned LUMEN
  D->>S: register or update tasks (cadence, objective, dependencies)
  D->>C: deploy the Control-M folder to dev
  D-->>I: check.result from CI and dev runs
  D->>I: decision for this commit in preprod?
  I-->>D: approved (standard tier)
  D->>D: deploy preprod, shadow run, evidence
  D->>I: decision for prod?
  Note over I: normal tier: approvals and change request first
  I-->>D: approved, decision id
  D->>D: deploy prod (jobs, tasks, Control-M folder)
  D-->>I: deployment.activated
```

## One interval, at run time (future state)

```mermaid
sequenceDiagram
  autonumber
  participant F as Landing (S3)
  participant S as Control service
  participant C as Control-M
  participant J as Domain job (LUMEN)
  participant U as Downstream task

  F->>S: file arrived (arrival function): input for interval 2026-12-03
  S->>S: all inputs of paninfo.datalake for 2026-12-03 complete?
  S-->>C: task.ready (paninfo.datalake, 2026-12-03) adds the condition
  C->>J: run Glue job (task, interval, order id)
  J->>S: claim interval (pending to running), get run_id
  J->>J: load landing to datalake, controls
  J->>S: complete run (counts, controls); watermark moves to 2026-12-04T00:00
  S->>S: who depends on paninfo.datalake? evaluate their next intervals
  S-->>C: task.ready (merchant_daily.base, 2026-12-03) when all its inputs are complete
  S-->>U: watermark.advanced (any subscriber)
```

## What PRISM writes into a domain repository

PRISM owns one folder in each domain repository and never touches anything else. Everything in it is generated: CI regenerates it from the specs and fails if a file was edited by hand (CLAUDE.md: generated code is never hand-edited).

```text
<domain repository>/
  prism/                                   # owned by PRISM, generated
    prism.lock                             # PRISM version, LUMEN version, digest of every spec
    specs/<system>/<object>.yaml           # the published specs (the source of truth once merged)
    run_groups/<group>.yaml
    models/<model>.yaml
    generated/
      jobs.json                            # one entry per job: engine (Glue, Lambda, stream), unit, sizing, arguments
      tasks/<task_key>.json                # task registrations for the control service
      orchestration.json                   # the neutral run plan: jobs, the tasks each runs, cadences
      controlm/<domain>.json               # Control-M Jobs-as-Code rendered from orchestration.json
  infra/                                   # the domain's own infrastructure code, which reads prism/generated
  .github/CODEOWNERS                       # /prism/ owned by the domain's data team
```

The domain's infrastructure code instantiates LUMEN's building block once, for example `LumenJobs(stack, jobs="prism/generated/jobs.json")`, which creates the Glue jobs, Lambda functions and stream jobs with the pinned LUMEN artefacts, roles scoped to the domain and the tags of D81. The domain keeps full control of its stacks; PRISM supplies data, not deploy scripts.

### How a change in PRISM maps to a pull request

| Change in PRISM | Files in the PR | What the release does |
| --- | --- | --- |
| New object onboarded | Spec, task registration, a job entry (or a member added to a run group), Control-M job | New task, job and table; first interval in dev |
| Column added (additive) | Spec, task registration (new digest) | Same job, new spec; the table gains the column on the next run |
| Breaking change (key, history, retype) | Spec, the SCD2 and backfill plan (D82 data gate), a one-off rebuild job if needed | IRIS classes it as normal tier; restore points are tagged before activation |
| Cadence, completeness rule, objective or dependency changed | Spec, task registration, Control-M job | The control service uses the new definition from the next interval; past intervals keep the definition they ran under |
| Size class changed (owner accepts a suggestion, D81) | Job entry moves from Lambda to Glue (or between units), Control-M job type | Same spec and task, different engine |
| Run group created or edited | Run group file, job entry, Control-M job | Members run in one Glue execution, each still its own task |
| LUMEN upgrade | `prism.lock` (LUMEN version) only | Every job of the domain moves to the new version together |

One PR per proposal. PRISM names the branch `prism/<object_key>-v<version>` (or `prism/lumen-<version>` for upgrades), with the spec's Jira key in front when it has one (`prism/PAY-123-<object_key>-v<version>`) and in the PR title and commit message, so Jira's development panel links the story to the PR (D85). It writes the PR description from the change facts (change class, columns added or removed, consumers affected, the data check results with links, the SCD2 plan if any), and keeps the draft linked to the PR so the studio shows "In review", "Merged" and the commit.

## PRISM and the domain repositories: access through a GitHub App

PRISM uses one **GitHub App**, installed by the organisation on the domain repositories it may write to (selected repositories, not all).

- **Permissions:** repository contents read and write, pull requests read and write, metadata read, checks read. No administration, no workflows, no secrets.
- **The PR is opened as the person.** PRISM uses the App's user access token for the signed-in person (they connect GitHub once), so the commit and the PR are theirs and PRISM can do only what that person may do in that repository. GitHub then refuses the author's own approval, which is the author-never-approver rule of D82 enforced where the review happens. Without a user token (an agent drafting overnight), PRISM falls back to the App's installation token, records the proposer in a `Proposed-by:` commit trailer, and a required check in the domain repository fails if an approver matches the proposer, or if an agent proposed and no person approved.
- **Branch rules:** a repository ruleset lets the App push only branches starting `prism/`; `main` is protected with required CODEOWNERS reviews and the checks below, with no bypass for the App.
- **Required checks in the domain repository:** regenerate `prism/` and compare (no hand edits), `lumen validate` on every spec and task with the pinned version (including that every dependency names a registered task and the dependency graph has no cycle), the separation check, IaC synth and lint, the Control-M Jobs-as-Code build, and `make scrub` where the repository leaves the organisation. These ship as one reusable workflow from LUMEN, so domains do not copy them.
- **Secrets:** the App's private key and webhook secret live in Secrets Manager in the studio account (an env var locally). Tokens are short-lived and minted per repository.
- **Webhooks to PRISM:** pull request opened, reviewed, merged or closed, and check results. That is how PRISM shows review status: GitHub reporting on a PR PRISM opened, not a run report from LUMEN.
- **Which repository:** a domain lists one or more repositories, added on the New domain wizard and the domain page (D84). Each entry has a URL, a base branch, and optionally the source systems it serves; one is the domain's default. A spec goes to its source system's repository if one is named, else to the default. A new domain or repository is a setting, not code. PRISM's existing `github_pr` spec store mode becomes "per domain repository".
- **Other Git hosts:** a small provider interface (open branch, commit, open PR, read status) has a GitHub implementation first.

## LUMEN as a central library

LUMEN is one repository and one versioned library that every domain uses. It does not run as a service.

**What is in it.** The load patterns (append, full, SCD1, SCD2, CDC, D63), Iceberg MERGE, landing to staging to datalake to base, built-in and spec controls, run groups inside one execution (D80), streaming and micro-batch loops that publish watermarks from their checkpoints, the control service client (claim an interval, report a run, advance a watermark), size class measurement (D81), the spec and task models it validates, and the evidence publisher. Entry points: `lumen.glue.main` (the Glue job script), `lumen.aws_lambda.handler`, `lumen.stream.main`, and the `lumen` command line (`lumen run`, `lumen validate`, `lumen tasks register`).

**How it is published, per release:**

| Form | Where | Used by |
| --- | --- | --- |
| Python package | CodeArtifact (a PyPI repository shared with the organisation) | Domain CI, Lambda image builds, local development, PRISM (validation only) |
| Glue wheel and entry script | Versioned S3 prefix in the shared artefacts account, for example `lumen/2027.01.1/` | Glue jobs, through `--additional-python-modules` and the script location |
| Lambda base image | ECR, pinned by digest (`lumen-lambda:2027.01.1`) | Lambda functions as container images, because PyIceberg and PyArrow exceed the Lambda layer size limit |
| Stream and EMR Serverless images | ECR | Streaming tasks (Kafka, Salesforce Pub/Sub API) and very large jobs |
| Infrastructure building blocks | CodeArtifact (a CDK construct library), or a Terraform module if the organisation uses Terraform | Domain infrastructure code |
| Reusable CI workflow | The LUMEN repository, by tag | Domain repositories' required checks |

**Access:** the artefact stores allow read to any principal in the organisation (`aws:PrincipalOrgID`) and write only to LUMEN's release pipeline. Releases are immutable, referenced by version and digest, and signed.

**Versions and upgrades.** Semantic versions. Each domain repository pins an exact version in `prism.lock`, and every job of that domain uses it, so one domain's upgrade never affects another (the release pin of D81, now per domain). An upgrade is a pull request: PRISM's "Upgrade LUMEN" action (or Renovate) opens it in one canary domain first, then the others; IRIS classes it by the release notes. LUMEN's own CI runs the conformance suite (the same synthetic fixtures through every engine, D79) before publishing, and publishes that evidence to IRIS. PRISM reads each release's capability manifest, `lumen-release.json`, published next to the wheel, so it only generates what the pinned version supports and blocks Publish otherwise (D90, `docs/lumen-capability-catalogue.md`).

## The control service: tasks, intervals and watermarks (future state)

### Why not "did it run today?"

A control table that records one row per table per business day answers "are my dependencies done?" well when every job is daily. Here some sources are streams (Kafka, the Salesforce Pub/Sub API), some arrive as micro-batches every few minutes (Qlik CDC files), some several times a day, and most daily, often T-1. A daily model may read a stream; a micro-batch may join a daily reference table. "Ran today" means nothing for a stream, and "the latest run succeeded" says nothing about *which data* it covered.

So the control service tracks **what data is complete**, not which jobs ran:

| Concept | Meaning |
| --- | --- |
| **Task** | One target table that something produces: an object's datalake table, its base table, a model. One per table, with a stable `task_id` and a readable `task_key` (`finance_accounting.aps.paninfo.datalake`). A task has an owner, a cadence, a completeness rule, a freshness objective and dependencies |
| **Cadence** | How the task advances: `daily` (with tempo T, T-1 or T-n and a calendar), `intraday` (fixed times or a count per day), `micro_batch` (every N minutes), `stream` (continuous), `on_demand` |
| **Interval** | The slice of data one run makes complete, as a half-open time range in data time: business date 3 December is `[2026-12-03T00:00, 2026-12-04T00:00)` in the domain's timezone; a 15-minute micro-batch is `[10:00, 10:15)`. Streams have no runs, but the service keeps hourly intervals for them for reporting |
| **Completeness watermark** | "This table is complete for all data up to time X" (`complete_through`). A batch task's watermark moves to the end of the last interval in an unbroken run of complete intervals (a failed interval holds it back). A stream task publishes its watermark from its checkpoint (event-time watermark minus allowed lateness) every minute |
| **Load state** | Where the next load reads from (file list, JDBC watermark, Kafka offsets, Iceberg snapshot id, D63). Different from the completeness watermark, and private to the task |
| **Dependency** | A task needs an upstream task to be complete up to some point before an interval can run |
| **Freshness objective** | How late a task's data may be: `max_latency` after an interval's end. `lag = now - complete_through` |

### Readiness: one call, any cadence

An interval `[start, end)` of task T is **ready** when:

1. **Its own inputs are complete**, by its completeness rule: the expected files for the interval have arrived (`expected_files`), a marker file has arrived (`marker_file`), the source's heartbeat or change stream has passed `end` (`source_heartbeat`, so a quiet overnight CDC source still closes its interval), or for streams, the event time (`event_time`).
2. **Every dependency is satisfied**, by its mode:
   - `aligned` (default): the upstream's `complete_through >= end - tolerance`. The upstream must cover the same data period.
   - `max_staleness`: the upstream's `complete_through >= end - staleness`. Reference data that may be a day old.
   - `informational`: lineage only; never blocks.

Because everything is compared in data time, cadences mix without special cases:

| Downstream | Upstream | Dependency | When it is ready |
| --- | --- | --- | --- |
| Daily base, interval 3 December | Stream datalake (Kafka) | `aligned` | When the stream's watermark passes 4 December 00:00 (plus its allowed lateness) |
| Daily model, 3 December | Intraday file object, 4 files a day | `aligned` | When all four intraday intervals of 3 December are complete |
| Hourly aggregate, 10:00 to 11:00 | Qlik CDC micro-batch every 15 minutes | `aligned` | When the CDC watermark reaches 11:00 |
| Micro-batch, every 15 minutes | Daily merchant reference table | `max_staleness: P1D` | While the reference table is complete to within a day |
| Daily T-1 base, 3 December | Daily T datalake of another domain | `aligned` | When that domain's task completes 3 December; the domains need not know each other's schedules |
| Stream joined to a stream | Stream | `informational` | Never blocked; the streaming engine handles alignment; lag adds up and is reported |

The answer names what is missing, so an operator never has to guess:

```text
GET /v1/tasks/finance_accounting.merchant_daily.base/readiness?interval_end=2026-12-04T00:00:00%2B10:00
{
  "task_key": "finance_accounting.merchant_daily.base",
  "interval": {"start": "2026-12-03T00:00:00+10:00", "end": "2026-12-04T00:00:00+10:00"},
  "ready": false,
  "blockers": [
    {"task_key": "finance_accounting.aps.paninfo.datalake", "mode": "aligned",
     "complete_through": "2026-12-03T00:00:00+10:00", "needed": "2026-12-04T00:00:00+10:00",
     "upstream_due_by": "2026-12-04T07:00:00+10:00", "owner": "finance_data_engineering"}
  ],
  "evaluated_at": "2026-12-04T05:12:09+10:00"
}
```

### Push and pull

- **Push (the normal path).** Each time a watermark advances, the service looks up the tasks that depend on it (one query on the reverse-dependency items below), evaluates each one's next pending intervals, and the first time an interval becomes ready it emits `task.ready` once (a conditional status change from `waiting` to `ready` makes it exactly once). A small bridge adds the matching Control-M condition through the Control-M Automation API, and the job waiting on it starts.
- **Pull (the check).** Every LUMEN job calls `claim` at start; the claim checks readiness again and refuses if the interval is not ready or is already running. Control-M jobs that run on a cycle (micro-batches) simply ask for their next ready intervals each cycle and process any they get, in order.

### Late data, restatement and reopening

- **Allowed lateness.** Streams and micro-batches declare `allowed_lateness`: the watermark trails the newest event time by that much, so most late events land before their interval closes.
- **Restatement.** Data that arrives after its interval completed (a late CDC change, a corrected file) is still loaded by the next run (MERGEs are idempotent, D63); the run reports which closed intervals it changed. The service bumps those intervals' `version` and emits `interval.restated`. The watermark does not move back. Each downstream run records the upstream versions it consumed (`inputs_consumed`), so the service can mark exactly the downstream intervals built from an older version as `stale`, and each downstream task's `on_upstream_restated` policy decides what happens: `rerun` (the service makes those intervals ready again, and Control-M reruns them), `notify` (the owner decides) or `ignore`.
- **Reopening.** When data was wrong rather than late (a bad file replaced, a backfill), an operator reopens an interval. The watermark **regresses** to the interval's start, the interval goes back to pending, readiness of downstream tasks drops for later intervals, and their completed intervals at or after that point are marked stale. This is an explicit operator action with a reason, recorded and published to IRIS, never automatic.
- **Backfill.** A range of intervals is reopened and run in order; the watermark advances again as the unbroken run of complete intervals grows.

### Freshness objectives and SLA

One rule for every cadence: an interval is **due** at `end + max_latency`, and it is **breached** if it is not complete by then. A daily T-1 task with `max_latency: PT7H` must complete 3 December by 07:00 on 4 December; a 15-minute micro-batch with `PT20M` must complete `[10:00, 10:15)` by 10:35; a stream with `PT5M` is breached whenever its lag exceeds five minutes.

- The service's monitor runs every minute over the open intervals ordered by due time (a sparse index), marks `at_risk` within `warn_before` and `breached` after, and emits `sla.at_risk` and `sla.breached`. A stream whose watermark has not moved for longer than its objective is breached even with no runs.
- A breach names the cause when it can: the task's own input missing (file not arrived), an upstream late (with that upstream's owner), or the task's run failing or slow.
- **Control-M** still alerts operators about its flows in real time (and its SLA Management job can watch a daily flow where the add-on is licensed). The control service is the record across all domains and cadences, and the source for freshness dashboards and IRIS's post-deploy verification.

### The API

The control table is private to the service; everything goes through the API (API Gateway with IAM authorisation, Lambda functions, DynamoDB), so the rules (watermarks move forward only through contiguous intervals, one run per interval, restatement and reopening) are enforced in one place and the table can change behind it. The API is `control-api/v1` (an OpenAPI document); the events are `control-events/v1`.

| Call | Who | Does |
| --- | --- | --- |
| `PUT /v1/tasks/{task_key}` | Domain pipeline at deploy | Registers or updates a task from `prism/generated/tasks/`, as a new definition version; checks every dependency exists and the graph stays acyclic |
| `GET /v1/tasks/{task_key}` | Anyone allowed | The definition in force and its history |
| `GET /v1/tasks/{task_key}/readiness?interval_end=…` or `?next=n` | Control-M jobs, LUMEN, operators | Ready or not, with blockers |
| `GET /v1/tasks/{task_key}/freshness` | Dashboards, PRISM (option A), consumers | `complete_through`, lag, objective, status, last run |
| `POST /v1/inputs` | The arrival function, stream heartbeats | Records a file, marker or source heartbeat for a task and interval |
| `POST /v1/tasks/{task_key}/intervals/{start}/claim` | LUMEN at job start | Moves the interval to running and returns a `run_id`, or refuses (not ready, already running) |
| `POST /v1/runs/{run_id}/complete` and `/fail` | LUMEN at job end | Records counts per layer and control results (D63), the closed intervals changed (restatement), and advances the watermark |
| `PUT /v1/tasks/{task_key}/watermark` | Stream jobs from their checkpoints | Advances a stream's watermark (forward only) |
| `POST /v1/tasks/{task_key}/intervals/{start}/reopen` | Operators | Regresses the watermark, with a reason |
| `GET /v1/domains/{domain}/freshness` | Dashboards | Every task of a domain, stalest first |

Events on the control bus: `watermark.advanced`, `task.ready`, `interval.restated`, `interval.reopened`, `interval.stale`, `sla.at_risk`, `sla.breached`. Control-M's bridge, the notification service and IRIS subscribe.

A job that cannot reach the API does not run (claim fails) or fails at the end without advancing its watermark; Control-M reruns it. Streams keep processing and report their watermark when the API is back. The API is regional and serverless; it is the one shared dependency on the run path, so it gets its own alarms and a tested restore.

### The DynamoDB items

One table per environment, in the control account, for every domain. A proposal to agree with the solution architect.

| PK | SK | Attributes |
| --- | --- | --- |
| `TASK#<task_key>` | `DEF` | `task_id`, domain, object, layer, `cadence` (type, tempo, calendar, every, times, timezone), `completeness` (rule, expected files, allowed lateness), `objective` (max latency, warn before), `dependencies` (task, mode, tolerance or staleness), `on_upstream_restated`, owner, notify, engine, unit, `controlm` (folder, job), `spec_digest`, `repository`, `commit`, `lumen_version`, `def_version` |
| `TASK#<task_key>` | `DEF#V#0008` | The definition as registered at that version; never changed |
| `TASK#<task_key>` | `DOWN#<downstream task_key>` | Reverse dependency: mode and tolerance. "Who depends on me" is one query |
| `TASK#<task_key>` | `WM` | `complete_through`, `contiguous_from`, `updated_at`, `source` (run id or checkpoint), `heartbeat_at`, `wm_version` |
| `TASK#<task_key>` | `IV#<interval_start>` | `interval_end`, `status` (pending, waiting, ready, running, complete, failed, stale), `version`, `due_at`, `sla_status`, `run_ids`, `inputs_consumed` (upstream task, interval, version), `completed_at`, def version used |
| `TASK#<task_key>` | `IN#<interval_start>#<input_id>` | A file, marker or heartbeat counted towards completeness (D44's loaded-file record) |
| `TASK#<task_key>` | `RUN#<started_at>#<run_id>` | Status, intervals covered, attempt, `group_run_id`, engine, unit, `lumen_version`, `spec_digest`, `controlm_order_id`, `controlm_run_no`, `execution_id`, times, error, cost share |
| `TASK#<task_key>` | `RUN#…#LAYER#<layer>`, `RUN#…#CTRL#<control_id>` | Counts per layer and Iceberg snapshot id; control results (D63) |
| `TASK#<task_key>` | `STATE#<hop>` | Load state per hop, `state_version` |
| `TASK#<task_key>` | `SIZE` | p90 figures, measured size class, promotion suggestion (D81) |
| `GRUN#<domain>.<group>` | `RUN#<started_at>#<group_run_id>` | Run group roll-up (D80) |
| `CAL#<calendar>` | `<year>` | Business days and holidays, for T-1 on business days |

| Index | Partition key | Sort key | Answers |
| --- | --- | --- | --- |
| `gsi_freshness` (on `WM`) | `DOM#<domain>` | `<complete_through>#<task_key>` | A domain's tasks, stalest first |
| `gsi_due` (sparse: open intervals) | `DUE#<shard 0-9>` | `<due_at>#<task_key>#<interval_start>` | The SLA monitor: intervals due soon or overdue, without scanning |
| `gsi_running` (sparse: running runs) | `RUNNING#<shard 0-9>` | `<started_at>#<run_id>` | Runs stuck past their timeout |
| `gsi_run` (sparse: runs) | `<run_id>`, or `<group_run_id>` | `SK` | Find a run from a log line, a Control-M order or IRIS evidence |

- **Writes that must not race:** claiming an interval is a conditional update (`ready` to `running`); completing a run updates the interval, the watermark (condition on `wm_version`) and the load state (condition on `state_version`) in one transaction; registering a definition puts the new version only if absent and moves `DEF` only if `def_version` is unchanged; inputs are recorded only if absent, so a repeated S3 event counts once.
- **Hot partitions:** a stream updates its `WM` item once a minute, far below a partition's limits; the sparse indexes are sharded ten ways.
- **Size:** layer and control rows are separate items, so no item approaches the 400 KB limit.
- **Retention:** definitions are kept; intervals, inputs and runs have a TTL (400 days proposed) and are exported to S3 for Athena first. Point-in-time recovery is on.

### Arrival tempo, cadence and objectives in the spec

The spec has `freshness_tier` and, since D182, an optional `refresh` block with `every` and `allowed_delay` (`docs/table-register.md`). It gains an `operations` block (additive, D27), from which PRISM generates the task registration:

```yaml
operations:
  cadence:
    type: daily               # stream | micro_batch | intraday | daily | on_demand
    tempo: T-1                # daily: data for business date D arrives on the next business day
    calendar: business_days   # calendar name from config
    every: null               # micro_batch: PT15M
    times: []                 # intraday: ["10:00", "14:00"]
  completeness:
    rule: expected_files      # expected_files | marker_file | source_heartbeat | event_time
    expected_files: 1
    allowed_lateness: PT0S    # streams and micro-batches
  objective:
    max_latency: PT7H         # due 7 hours after the interval ends: 07:00 the next day
    warn_before: PT30M
  depends_on:                 # beyond lineage; models get their inputs as aligned dependencies
    - {task: finance_accounting.ref.merchant_category.datalake, mode: max_staleness, staleness: P1D}
  on_upstream_restated: rerun # rerun | notify | ignore
```

Datalake tasks of file, CDC and JDBC objects depend on their inputs through `completeness`; base tasks depend on their datalake task (aligned); models depend on each input (aligned unless the model says otherwise). PRISM derives these from the spec and lineage, so most specs only state cadence and objective. Daily tasks keep stamping `etl_business_date` with the interval's date.

## Orchestration with Control-M (future state)

Control-M already runs the organisation's jobs, so it runs these too. PRISM generates the definitions; it never schedules anything itself.

> **Updated by D94** (`docs/master-workflows.md`, "Rendering for Control-M"): Control-M does not start Glue directly. Its jobs run the organisation's existing launcher script on a scheduler host with a parameter file (the AWS job to start, its workers, extra settings), and the launcher starts the Glue job or Lambda function. PRISM therefore generates one parameter file per job, in the launcher's format from a template in config, plus the Jobs-as-Code folder whose jobs call the launcher. Where the table below says `Job:AWS Glue` or `Job:AWS Lambda`, read "the launcher with that job's parameter file".

PRISM writes `orchestration.json`, a neutral plan (jobs, the tasks each runs, cadences), and renders it to **Control-M Jobs-as-Code** JSON in `controlm/<domain>.json`. The rules about time and dependencies live in the control service, so the Control-M side stays simple, and another scheduler would only need another renderer.

| Task cadence | In Control-M |
| --- | --- |
| `daily` (any tempo) | A job ordered every day on the domain's calendar that waits on the `task.ready` condition for that day's interval, then runs `Job:AWS Glue` (action Run Job) or `Job:AWS Lambda` by size class, through the domain account's connection profile. The job passes the order date; the control service maps it to the interval |
| `intraday` | One job per slot, or a cyclic job, each waiting on the ready condition of its interval |
| `micro_batch` | A cyclic job every N minutes; each cycle claims the next ready intervals and processes them in order, or ends with nothing to do |
| `stream` | Not a Control-M run: a long-running job (EMR Serverless streaming or a container service) supervised by its platform, restarted on failure. Control-M can start it and run a daily health check against its freshness. Its health is its watermark lag |
| A run group (D80) | One job that runs one Glue execution for its members; it starts when all members are ready, or runs the ready ones at a wait limit |
| Folder | One per domain (or per source system with its own unit, D81), names from config |
| Retries | Control-M's rerun settings; loads are idempotent (D63) |
| Notifications | Control-M notifications from the spec's `notify` |

Every job passes the same arguments to LUMEN (`lumen-job/v1`): `task_key` (or `run_group`), the order date or interval, `spec_path` and `spec_digest`, and Control-M's order id and run number. LUMEN refuses a spec whose digest differs.

**File arrival.** Files land in S3, which Control-M's local file watcher does not see. S3 event notifications on the landing prefix trigger a small LUMEN arrival function in the domain account, which reports the input to the control service (`POST /v1/inputs`); the service decides whether the interval is now complete and emits `task.ready`. If the organisation licenses a Control-M module that watches object storage, it can replace the S3 notification, but completeness is still decided by the service.

**Reruns and backfill.** Operators rerun a job in Control-M (the claim allows a failed interval to run again) or reopen intervals through the control service for a backfill. Reprocessing a file already loaded (D44) is a job argument. PRISM does not start runs in AWS; in the local demo, Run now and Reprocess stay.

## What PRISM shows about runs (open choice, future state)

PRISM receives nothing from LUMEN either way; the question is whether it may *read* the control service.

| | A. Read-only freshness in PRISM (recommended) | B. No run status in PRISM |
| --- | --- | --- |
| The studio shows | Per object: version deployed per environment, freshness (complete through, lag, objective), last runs, blockers, rows in datalake (D77), size class suggestions | Specs, PRs and their status, tests on fixtures; links to Control-M and the freshness dashboard |
| Access | `GET` calls on the control API only | None |
| Coupling | PRISM depends on the read side of `control-api/v1` | None |
| Size class suggestions (D81) | Shown to the owner, who accepts with a new PR | Seen in the dashboard; the owner changes the class in PRISM |

Recommendation: **A**, behind a config switch (`control_service.read_status`). Engineers see whether what they proposed is deployed and fresh without leaving the studio; PRISM still never writes run data and LUMEN never calls PRISM. Operators use a freshness dashboard on `GET /v1/domains/{domain}/freshness` either way.

## IRIS on the release path

IRIS takes over once a change has merged and run in dev. A **release** is a commit on a domain repository's `main` that the pipeline promotes unchanged; `prism.lock` and the generated files say exactly which specs, task definitions and LUMEN version are in it.

| Evidence | From | When |
| --- | --- | --- |
| `change.proposed` (change facts, PR link, proposer) | PRISM | When the PR opens |
| `check.result` for PRISM's data checks and data gates (D82) | PRISM | Before the PR opens, linked in it |
| `change.approved` | The domain pipeline, from the PR's reviews | At merge |
| `check.result` for CI checks, dev runs, preprod shadow runs | The domain pipeline, LUMEN | As they run |
| `run.event`, freshness breaches, reopened intervals | The control service | After each run or event, so IRIS can watch the verification window after prod |
| `deployment.activated`, `deployment.rolled_back` | The domain pipeline | After each deploy or rollback |

The preprod and prod stages call IRIS's decision API with the commit and fail on anything but approved. IRIS's subject gains a `kind` of `domain_release` (repository, commit, spec digests, LUMEN version), a minor version of `iris-evidence/v1`. A rollback is a revert commit through the same pipeline, plus, for a change that rewrote history, rolling tables back to the restore point the pipeline tagged before activation (D82) and reopening the affected intervals. LUMEN's releases go through IRIS too, with the conformance suite as evidence.

**Release scope from Jira.** Each `change.proposed` carries the spec's Jira keys as work item references (D85). IRIS can read those stories, their acceptance criteria and status through the same Jira and Confluence MCP servers PRISM uses for drafting, to show a release's scope next to its evidence and flag a story that is not done or has no evidence for an acceptance criterion. The detail belongs to the IRIS repository.

## The contracts

| Contract | Owner | Written by | Read by |
| --- | --- | --- | --- |
| `prism-spec/v1` (generated from PRISM's Pydantic models) | PRISM | PRISM | LUMEN, domain CI |
| `prism-model-spec/v1`: a model spec file, named in its job config (D155) | PRISM | PRISM | LUMEN, domain CI |
| `prism-bundle/v1`: the `prism/` folder layout, `prism.lock`, `jobs.json`, `tasks/`, `orchestration.json` | PRISM | PRISM | LUMEN's building blocks and CI workflow, domain pipelines |
| `prism-job/v1`, `prism-run-group/v1`, `prism-model/v1`: one job config per object, run group or model (D86, D91, D129; models carry their compiled Spark SQL, D155) | PRISM | PRISM | LUMEN, domain pipelines and CI |
| `prism-group-run/v1`: the record of one group execution, a roll-up with one entry per member (D91) | PRISM (proposed to LUMEN) | PRISM locally, LUMEN in AWS | PRISM, IRIS |
| `lumen-job/v1`: the arguments every job takes | LUMEN | Control-M definitions (generated by PRISM) | LUMEN |
| `control-api/v1`, `control-events/v1` | The control service's owner (the platform team with the architect) | Domain pipelines, LUMEN, the arrival function, the service | Control-M bridge, dashboards, IRIS, PRISM under option A |
| `lumen-release/v1`: the capability manifest of each release (D90) | LUMEN | LUMEN's release pipeline | PRISM, domain CI (`lumen.check`), IRIS |
| `iris-evidence/v1`, `iris-decision/v1` | IRIS | PRISM, domain pipelines, the control service; IRIS | IRIS; domain pipelines |

`run-request/v1`, `run-event/v1` and `run-result/v1` from D79 are no longer needed between products: Control-M passes `lumen-job/v1` arguments, and runs are reported to the control service.

**How contracts change.** Each owner keeps JSON Schemas (or the OpenAPI document) under `contracts/<name>/<major>/` with golden examples and publishes them in its package. The major version is in the name. Minor versions are additive only, and readers ignore what they do not know. A major change runs alongside the old one for a stated period (the API serves `/v1` and `/v2` together). Each reader adds the examples it relies on to the owner's golden folder, so the owner's CI catches a breaking change.

## Accounts

| Account | Holds | Owned by |
| --- | --- | --- |
| Domain accounts (one per domain and environment, existing) | The domain's jobs, stream jobs, landing and lake buckets, Glue Data Catalog databases, source secrets, the arrival function | The domain |
| Studio | PRISM (ECS Fargate behind an internal load balancer and the organisation's SSO), its database (drafts, versions, PR links), the GitHub App key, Bedrock access for drafting | PRISM team |
| Control (per environment) | The control service: API, functions, table, control bus, the Control-M bridge, the freshness dashboard | Platform team, with the architect |
| Shared artefacts | CodeArtifact, the LUMEN S3 prefix, ECR | Platform team; LUMEN's pipeline writes |
| Governance | IRIS and its evidence archive with S3 Object Lock | Data Operations |
| Control-M | As the organisation runs it today; its connection profiles reach each domain account | Scheduling team |

## IAM

| Principal | May do |
| --- | --- |
| PRISM | Its own database; the GitHub App key; publish evidence to IRIS; `GET` on the control API under option A; nothing in domain accounts |
| Control-M connection profile, per domain account | Assume a role there that may only start and watch that domain's Glue jobs and invoke its Lambda functions (by name prefix), and read their logs |
| Domain job roles (per unit, D81) | The domain's source secrets, landing and lake prefixes and catalog databases; LUMEN artefacts; control API calls for the domain's tasks (claim, complete, fail, watermark); publish evidence |
| Arrival function | `POST /v1/inputs` for the domain's tasks |
| Domain pipeline deploy role | Deploy the domain's stacks; deploy its Control-M folder through the Automation API; `PUT /v1/tasks/{task_key}` for the domain's tasks; call IRIS's decision API |
| Operators | `reopen` and reads on the control API, through SSO |
| Control-M bridge | Add conditions through the Control-M Automation API |

The control API checks that the calling role's domain tag matches the domain in the `task_key` (a Lambda authoriser on the IAM identity), so a domain cannot claim, complete or register another domain's tasks; reading another domain's freshness is allowed, because dependencies cross domains. Inside the service, table keys start with the domain as well. People sign in through IAM Identity Center; service control policies stop anyone deleting the control table, turning off its point-in-time recovery, shortening the evidence archive's retention, or deploying to production outside a pipeline.

## Networking

- PRISM needs outbound HTTPS to GitHub (or GitHub Enterprise) and to Bedrock, and the control API under option A; no route to source systems or domain accounts.
- The control API is a private API Gateway endpoint reached through `execute-api` VPC endpoints from the domain accounts, the studio and the Control-M network.
- Domain jobs reach S3 through a gateway endpoint and Glue, Secrets Manager, KMS and CloudWatch through interface endpoints. JDBC and streaming sources are reached as each domain does today.
- Control-M reaches each domain account's AWS APIs as it does for existing jobs; the bridge reaches the Control-M Automation API endpoint.
- Design-time source operations (test connection, list tables, profile) run in PRISM locally. Where the studio cannot reach sources, onboarding uses uploaded samples and table lists exported by the domain.

## The shared data plane

- Each domain's tables are Iceberg on S3 in its own account, in its own Glue Data Catalog databases, merge-on-read, names from config.
- Only the domain's job roles write them. Column classification in the spec becomes Lake Formation tags, applied by LUMEN when it creates or alters a table. A model that reads another domain's tables uses Lake Formation cross-account sharing granted by the owning domain, and depends on that domain's task through the control service.
- PRISM does not read domain data in AWS. IRIS never does: evidence carries counts and hashes, never rows (D82).
- Table maintenance (compaction, which merge-on-read needs; snapshot expiry; orphan files) runs as Glue's automatic table optimizers or as a LUMEN maintenance job in each domain's Control-M folder. Snapshot expiry keeps the snapshots tagged as restore points (D82).

## Observability and correlation

| Field | Set by | Meaning |
| --- | --- | --- |
| `task_key`, `task_id` | PRISM | The target table |
| `spec_version`, `spec_digest` | PRISM | The exact spec |
| `repository`, `commit`, `lumen_version` | Domain pipeline | What is deployed |
| `controlm_order_id`, `controlm_run_no` | Control-M | The scheduled run |
| `run_id`, `group_run_id`, `interval`, `execution_id` | Control service, LUMEN | One run, its group, the data it covered, the Glue or Lambda run |
| `release_id`, `decision_id` | IRIS | The release and the decision that let it through |

LUMEN writes structured JSON logs with these fields in each domain account, shared to a monitoring account through CloudWatch cross-account observability, and per-task metrics in embedded metric format (D80). From a Control-M alert, the order id finds the run (`gsi_run`); the run's `commit` and `decision_id` lead to the PR and the IRIS release; the readiness call names the upstream holding things up.

## Failure handling

| Failure | What happens |
| --- | --- |
| GitHub is down when someone proposes | The draft stays in PRISM marked "PR not opened"; PRISM retries and says so |
| Someone edits generated files by hand | The regenerate-and-compare check fails the PR |
| A job fails | Control-M reruns it; the interval stays claimable; loads are idempotent (D63) and the watermark only moves on success |
| A job crashes without reporting | `gsi_running` shows the run past its timeout; the service marks it failed and the interval claimable again |
| A file never arrives | The interval stays waiting and is breached at its due time, with "input missing" as the cause |
| A quiet source (no changes overnight) | `source_heartbeat` closes the interval from the source's heartbeat; without one, the interval waits and the owner is told why |
| Late data | Loaded by the next run; intervals restated; stale downstream intervals rerun or flagged by policy |
| Wrong data | An operator reopens the intervals; the watermark regresses; downstream readiness follows |
| The same S3 event twice | Counted once (conditional write) |
| A `task.ready` event lost | The daily job's own claim at its latest start time checks readiness; the bridge also reconciles open conditions every few minutes |
| The control API is unavailable | Jobs do not start or do not advance watermarks; Control-M reruns them; streams buffer their watermark reports. Its own alarms page the platform team |
| IRIS is down | Runs carry on; evidence waits; preprod and prod stages fail closed |
| A bad spec release | Revert commit through the pipeline; tables rolled back to the restore point and intervals reopened if needed |
| A bad LUMEN version | The canary domain catches it; otherwise a PR moves each domain's pin back |

## Local development

The demo stays as it is: PRISM's local engine, Run now and local run control play the parts of Control-M, AWS and the control service.

| Setup | How |
| --- | --- |
| PRISM alone (default) | `python -m prism serve`, as today |
| PRISM generating domain PRs | A local bare Git repository (or a test repository on GitHub) set as a domain's repository; Propose writes the `prism/` folder and opens the PR there; the domain checks run locally |
| Running a generated bundle | A local control service (`lumen control serve`, the same API over SQLite with the same keys) and `lumen run --bundle <repo>/prism --task <task_key> --interval 2026-12-03` running a job as Control-M would; `lumen plan run` walks the plan by readiness, standing in for Control-M, including a simulated micro-batch and a stream watermark |
| With IRIS | IRIS's local server on another port; `iris.url` set |
| Control-M definitions | Validated by the Automation API's build command in CI where the Control-M CLI is available; real runs in a Control-M test environment |

Port numbers come from env vars (D73).

## How we get there

Steps 1, 2, 4 and the first part of 5 are the "now" above; step 3 and the Control-M renderer are future state.

1. **Generator in PRISM.** `prism-bundle/v1` (specs, `jobs.json`, then task registrations, `orchestration.json` and the Control-M renderer) and the spec's `operations` block, with golden-file tests. Local, no AWS.
2. **Domain PRs.** The GitHub App, the provider interface, Propose opening a PR as the person, PR status in the studio, the reusable domain checks.
3. **Control service, locally first.** `control-api/v1` over SQLite: tasks, intervals, watermarks, readiness, restatement, objectives; then the AWS deployment with the architect.
4. **LUMEN library from PRISM's Spark code** (D79 step 2, now as a library): package, Glue entry point, Lambda image, stream loop, control client, CDK construct, published to the artefact stores.
5. **One domain in dev**, then preprod and prod with IRIS gates, then the other domains, each by a PR.

## Open questions

- The ITSM tool for change requests: likely BMC Helix ITSM (change REST API), to confirm, along with the access IRIS would need to create and update change requests.
- Option A or B for run status in PRISM (recommended: A, read-only, behind a switch).
- The control service with the solution architect: who owns and builds it, whether its table is one per environment (proposed), and whether the task, interval and watermark model replaces or extends their daily design.
- How Control-M learns that a task is ready: conditions added by the bridge (proposed), or Control-M polling the readiness API.
- Which sources can send heartbeats (Qlik, Kafka, Salesforce), so quiet periods close intervals.
- Whether the SLA Management add-on is licensed in Control-M.
- Whether domain repositories use CDK or Terraform, which decides the form of LUMEN's building block.
- GitHub user access tokens for every PRISM user, or the installation token with the separation check.
- Where streaming tasks run (EMR Serverless streaming or a container service) and who supervises them.
- TTL for intervals and runs, and evidence retention (IRIS's Object Lock period).
