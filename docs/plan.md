# PRISM prototype plan

Goal: in four weeks, prove that one declarative spec takes an Adyen Settlement details CSV from landing to base, tested, reconciled and visible, with an AI agent drafting the spec and a person reviewing, editing and publishing it from the UI without writing YAML by hand.

## Demo story (about six minutes)
1. Open PRISM. The `finance_accounting` domain shows its objects, health and lineage.
2. Add the `adyen` source system to the domain from a form (connector `file_csv`, landing location).
3. Upload a sample Settlement details CSV. PRISM profiles it, and the onboard agent drafts the spec: columns, types, key, freshness tier, DQ rules.
4. Review the draft in the spec editor: a column grid with types, required flags and key order, plus tests. Change one thing (for example add a currency pattern), watch the YAML preview update, and see validation pass.
5. Approve and publish. The spec is committed to Git and published to the metadata database as version 1.
6. Run it: staging → datalake → base. Generated tests and reconciliation pass, including "every batch balances to its payout".
7. Re-send the file with an extra column. PRISM flags the schema change before the lake, shows what it affects, and opens the spec editor with the new column already added. Approve, publish version 2, re-run.

## Scope
| In the prototype | Out (later) |
| --- | --- |
| `finance_accounting` domain | Other domains (the UI can create them; only this one is tested) |
| Adyen Settlement details report, CSV | Other Adyen reports |
| File connector (local folder, S3 prefix later) | API, CDC and event connectors |
| Landing, staging, datalake, base (base from one or more objects, D50) | Master (allowed by the model spec, D50) and mart |
| End-of-day tier | Intraday and near real-time |
| Generated tests, reconciliation, schema-change check | Full DQ rule library |
| React UI, FastAPI, MCP server, one onboard agent | More agents |
| Form-based spec editor for new and existing specs; create domain and source system | Raw YAML editing in the UI, retiring specs, backfills after breaking changes |
| One person approves and publishes | Logins, roles, multi-person approval |
| Synthetic data only | Real files, production access |

## Architecture
One Python core holds all logic. Three thin front ends sit on it:
- React UI → FastAPI → core
- Claude Code → MCP server → core
- Onboard agent (Strands, Claude via Bedrock or the Anthropic API) → MCP server → core

Core keeps work-in-progress spec drafts in the metadata database, writes approved specs to Git, publishes them to the metadata database, and drives the engine (Spark Declarative Pipelines) that loads the lakehouse.

When the UI asks for an AI draft, FastAPI calls a drafter interface in core; the onboard agent is registered as one implementation through config, and a rule-based drafter in core is the other. FastAPI never imports the agent.

| Part | Choice |
| --- | --- |
| UI | React, Vite, TypeScript, Tailwind + shadcn/ui, TanStack Query, React Flow, Monaco (YAML preview and diff). Proposed for the editor, to approve before adding: React Hook Form, TanStack Table, openapi-typescript |
| API | FastAPI |
| Core | Python 3.11+, Pydantic, Jinja2, SQLAlchemy, Alembic |
| Engine | PySpark 4.1, Spark Declarative Pipelines, Iceberg |
| Metadata | Postgres (Docker); SQLite fallback |
| AI | Strands Agents, Claude, official MCP Python SDK |
| CI | GitHub Actions |

## Data flow
The source is Adyen's [Settlement details report](https://docs.adyen.com/reporting/settlement-reconciliation/transaction-level/settlement-details-report): one row per journal entry (Settled, Refunded, Chargeback, Fee, MerchantPayout and others), 17 standard columns, files named `settlement_detail_report_batch_<N>`. Fee and MerchantPayout rows have no PSP reference, so the key cannot rely on it alone. Accounts can add report columns, so the header is always compared with the spec.

| Layer | What happens | Table | Checks |
| --- | --- | --- | --- |
| Landing | File kept as delivered, under `load_date=YYYY-MM-DD/` | Files only | Arrived, not empty, file hash not loaded before |
| Staging | Parsed with the spec's types; header compared with the spec; landing columns added | `staging.fin_adyen_settlement_detail` | Row count = file rows; required columns present; types parse; schema change stops the load |
| Datalake | Source-like Iceberg table, append-only, partitioned by load date | `datalake.fin_adyen_settlement_detail` | Rows for this `batch_id` = staging rows |
| Base | snake_case, typed amounts, UTC timestamps, business key, de-duplicated MERGE | `base.fin_adyen_settlement_detail` | Key unique and not null; datalake-to-base counts reconcile; each batch balances to its payout |

Settlement entries do not change after a batch closes, so base uses SCD1 with duplicate skipping. SCD2 stays one word in the spec for objects that need history.

## The spec
See `specs/finance_accounting/adyen_settlement_detail.yaml`. Two things to confirm on the first realistic sample: the key, and the payout-balance rule (Adyen's page implies it but does not state it).

YAML stays the stored format, and core writes it. The spec editor edits a structured draft, core turns the draft into YAML with a canonical writer (fixed key order, one column per line), and loading that YAML back gives the same model. Comments do not survive the writer, so anything a comment says today moves into `description` fields on the spec, its columns and its tests.

Domains and source systems are specs too: `specs/<domain>/_domain.yaml` holds the domain's name, owner, description and its source systems (name, connector, default landing location). The UI creates and edits them through the same draft, approve and publish path as object specs.

### Spec lifecycle
| State | Where it lives | Who moves it on |
| --- | --- | --- |
| Draft | `spec_draft` row in the metadata database; edited by the form, the rule-based drafter or the agent | Anyone editing; validation runs on every save |
| Approved | A Git commit (local mode) or an open pull request (GitHub mode) | A person presses Approve; only a draft that validates can be approved |
| Published | `spec_version` and the derived tables in the metadata database, read from the committed YAML | A person presses Publish (local mode), or Publish becomes available once the pull request is merged (GitHub mode) |

Editing a published spec starts a new draft from the published version. One open draft per object at a time.

Spec store modes, set in `config.yaml`:
- `local_git` (default, used for the demo): Approve commits the YAML to the configured spec branch of the local checkout; Publish reads it from that commit. Nothing is pushed, so the demo needs no network.
- `github_pr`: Approve pushes a branch and opens a pull request; the draft shows the pull request link and status. Publish reads the merged commit. Nothing is ever pushed to the default branch directly.

### Changes to existing specs
The editor compares the draft with the published version and labels the change:
- Compatible: new optional column, new or changed test, description, owner, file pattern widening.
- Breaking: key change, column removed or renamed, type narrowed, `history` changed, required flag added on an existing column.

A breaking change shows what it affects (lineage and tests) and needs an extra confirmation before approval. The prototype does not backfill or rebuild base after a breaking change; it says so on screen.

## Metadata database
Approved specs in Git are the source of truth; publishing loads them into the database, where the UI, MCP server and agent query them. Drafts live only in the database until they are approved.

| Table | Holds | Written by |
| --- | --- | --- |
| `domain` | Name, owner, description | Domain spec publish |
| `source_system` | System, connector type, default landing location | Domain spec publish |
| `object` | Name, tier, load mode, current spec version | Spec publish |
| `column_def` | Name, source header, type, required, pattern, description | Spec publish |
| `spec_version` | YAML text, Git commit, approver, time | Publish |
| `spec_draft` | Kind (domain or object), target, base version, draft content, status (draft, approved, published, discarded), change class, validation errors, pull request link, author, times | Spec editor, drafters, approve and publish |
| `sample_file` | Uploaded sample: name, size, hash, stored path, profile result | Upload and profile |
| `job` | Kind (profile, ai_draft, run, publish), status, progress, result, error, times | Core job runner |
| `rule` | Generated and business tests | Spec publish |
| `lineage_edge` | File → staging → datalake → base, column level | Spec publish |
| `run` | `batch_id`, file, start, end, status, rows per layer | Engine |
| `recon_result` | Check, expected, actual, pass/fail | Engine |
| `test_result` | Test, run, pass/fail, sample failing rows | Engine |
| `schema_event` | Columns added, removed or retyped; decision; draft opened from it | Connector |
| `agent_action` | Agent, tool, input summary, result, user, time | MCP server |

## React UI
| Screen | Shows | Actions |
| --- | --- | --- |
| Domain home | One card per object: tier, last run, tests passed; the domain's source systems; open drafts and their state | Open an object; New domain; Add source system; Onboard a source object; open a draft |
| Domain and source forms | Domain name, owner, description; source system name, connector, default landing location | Save draft; Approve; Publish |
| Onboard wizard | 1 Pick domain and source system → 2 Upload sample CSV → 3 Profile (columns, inferred types, nulls, distinct counts, candidate keys) → 4 Draft (rule-based now, Draft with AI when the agent is ready) → 5 Spec editor → 6 Approve and publish → 7 Run and watch | Next and back; Draft with AI; Approve; Publish; Run |
| Spec editor (shared by the wizard, Edit spec and the schema-change banner) | Sections: Basics (object name, owner, description, tier, load mode); Source (connector, location, file pattern with a match check against the sample); Columns grid (name, source header, type with precision and scale for decimals, required, pattern, key, description, plus read-only profile stats); Key order; Base (history, dedupe); Schema-change policy; Tests (generated toggles, business tests with name, rule and description). Side panel: live YAML preview, diff against the published version, validation errors linked to their fields, change class | Add, remove and reorder columns; Save draft; Discard; Approve (blocked until valid; extra confirmation when breaking) |
| Object page | Tabs: Spec (read-only YAML, versions, open draft), Lineage, Runs, Tests, Data (first 50 base rows) | Edit spec; Run now; compare versions; accept or reject a flagged schema change |

A schema change shows as a banner on the object page with the new column, its impact and the proposed spec diff. Accept opens the spec editor with the change applied as a draft. "Ask PRISM" is the assistant panel (D100, `docs/assistant.md`).

Validation lives in core only: the form sends the draft to FastAPI, Pydantic validates it, and errors come back with field paths that the form shows beside the field. TypeScript types for the API come from the FastAPI OpenAPI schema, so the UI does not keep its own copy of the spec rules.

Long steps (profile, AI draft, run, publish) run as jobs; the UI polls the job and shows progress.

Uploads accept CSV only, up to a size limit set in config, and land in a gitignored samples folder. The upload screen says that only synthetic files may be used.

## API
Beyond the read routes (domains, objects, spec, lineage, runs, tests, data):

| Route | Does |
| --- | --- |
| `GET /spec-schema` | JSON Schema of the spec and domain models, for form hints |
| `POST /domains/drafts`, `POST /domains/{domain}/sources/drafts` | Start a domain or source system draft |
| `POST /samples` | Upload a sample CSV |
| `POST /samples/{id}/profile` | Profile it (job) |
| `POST /drafts` | Start an object draft from a profile, rule-based or AI (job when AI) |
| `POST /objects/{object}/drafts` | Start a draft from the published spec (Edit spec) |
| `GET /drafts/{id}`, `PUT /drafts/{id}` | Read and save a draft; saving validates and returns errors and the change class |
| `GET /drafts/{id}/yaml`, `GET /drafts/{id}/diff` | Generated YAML and the diff against the published version |
| `POST /drafts/{id}/approve`, `POST /drafts/{id}/publish`, `DELETE /drafts/{id}` | Approve, publish, discard |
| `POST /objects/{object}/runs` | Run now (job; local/dev only) |
| `GET /jobs/{id}` | Job status |

## MCP server
| Tool | What it does | Writes |
| --- | --- | --- |
| `search_catalog` | Objects and columns by words, optionally per domain | No |
| `get_spec` | Current YAML and version | No |
| `get_lineage` | Upstream and downstream edges | No |
| `get_run_status` | Latest runs, rows per layer, reconciliation, tests | No |
| `preview_data` | Up to 50 rows from one layer | No |
| `profile_file` | Columns, inferred types, null rates, candidate keys | No |
| `draft_spec` | Drafts and validates a spec from a profiled file, or a change to an existing spec; saves it as a draft for a person to review in the UI | Draft only |
| `run_pipeline` | Runs one object end to end | Local/dev only |
| `explain_failure` | Reads a run's tests and schema events; names the likely cause | No |

Guardrails: read-only DB user for reads; agent writes go only to drafts; approving and publishing always need a person in the UI or the CLI; `run_pipeline` refuses anything but local/dev; every call logged to `agent_action`; no tool returns credentials.

Register for Claude Code (writes `.mcp.json`, which is committed):
```bash
claude mcp add --transport stdio --scope project prism -- python -m prism.mcp
```

## Agents, tests and test data
- **Rule-based drafter (code, not AI):** snake_case names from headers, types from the profile, required from null rate, key from candidate keys, tests from the platform standard. Lets the wizard work before the agent exists and gives the agent a starting point.
- **Onboard agent:** calls `profile_file`, loads skills, calls `draft_spec`, retries until Pydantic accepts (max three tries), then leaves the draft for a person in the spec editor.
- **Skills, chosen by rules:** `connector: file_csv` → `skills/file-csv-connector/`; `system: adyen` → `skills/adyen-settlement/`; `skills/platform-standards/` always.
- **Generated tests (code, not AI):** key unique, key not null, required not null, types parse, currency pattern, row counts per layer, SCD2 rules when used. Business tests in the spec compile to SQL the same way.
- **Synthetic data:** a seeded generator writes `settlement_detail_report_batch_<N>.csv`: mostly Settled rows, some Refunded, Chargeback and Fee rows, one balancing MerchantPayout per batch. Fixtures: a clean batch; the same batch re-sent; a batch with an extra column; a batch with a bad currency and a missing batch number.
- **UI tests:** Vitest for components (column grid, key order, YAML preview, error mapping); one Playwright smoke test that onboards the clean fixture through the wizard against a local API.

## Four-week plan
Each week ends at a gate; week 2 starts only when the CLI run reconciles. The UI work moves earlier than in the first plan: the spec editor and the wizard run without AI in week 3, and the agent plugs into them in week 4. The MCP tools are thin wrappers over core functions that already exist by then, which is what makes week 4 fit.

### Week 1: Spec and engine (gate: CLI run passes reconciliation)
- [ ] Repo, CLAUDE.md, Docker Compose working
- [x] Spec models in Pydantic, including `description` fields and the domain spec model; the Adyen spec validates
- [x] Canonical YAML writer, with a round-trip test (load, write, load gives the same model); JSON Schema export
- [x] Synthetic generator and the four fixture files
- [x] `file_csv` connector: landing columns, schema-change check
- [x] Staging, datalake, base on Iceberg, with the MERGE into base (local PyIceberg engine, D19; Spark/SDP engine next)
- [x] Generated tests and row-count reconciliation

### Week 2: Metadata, API and the first screens (gate: a source system created in the UI is published, and the UI shows lineage and runs)
- [ ] Postgres schema with Alembic, including `spec_draft`, `sample_file` and `job`; `prism publish`
- [ ] Spec lifecycle in core: draft, validate, approve, publish, discard; `local_git` store; change classification
- [ ] Profiler and rule-based drafter in core
- [ ] Core job runner for long steps
- [ ] FastAPI routes: the read routes, plus domain and source drafts, approve, publish, jobs
- [ ] React app shell; domain home; object page (read-only); domain and source system forms
- [x] Demo slice ahead of the metadata database: app shell, domain home, object page (spec, runs, tests, schema changes, data), Run now with synthetic samples, spec editor preview with live YAML, field errors and change label (D22 to D25)

### Week 3: Spec editor and onboarding without AI (gate: the clean fixture is onboarded, published and run from the UI with no hand-written YAML)
- [ ] FastAPI routes: samples, profile, object drafts, YAML, diff, runs
- [ ] Spec editor: sections, column grid, key order, tests, live YAML preview, diff, field-level errors, change class
- [ ] Onboard wizard steps 1 to 7 with the rule-based drafter
- [ ] Edit spec from the object page, including the breaking-change confirmation
- [ ] Run now from the UI with job progress
- [ ] Vitest for the editor; Playwright smoke test for the wizard

### Week 4: MCP, agent and demo (gate: clean dry run from an empty database)
- [ ] MCP server with the nine tools; `.mcp.json` committed; every call logged to `agent_action`
- [ ] The three skills completed
- [ ] Onboard agent behind the core drafter interface; Draft with AI in the wizard
- [ ] Schema-change banner; Accept opens the spec editor with the change applied
- [ ] Payout-balance business test confirmed
- [ ] Scripted demo from an empty database, rehearsed twice

### If a week runs late
Cut in this order, and record each cut in `docs/decisions.md`: the `github_pr` store (keep `local_git`); breaking-change impact detail (keep the label and the confirmation); MCP tools the demo does not use (`search_catalog`, `get_lineage`, `preview_data`); the Playwright smoke test (keep Vitest); "Ask PRISM". The form editor, the wizard without AI and the agent draft are not cut.

## Model designer: base and master from several objects (D50 to D52)
Onboarding ends at the datalake: one delivered file or table becomes one source object. Base and master are built on a separate page, **Models** (`#/models/:domain`), from one or more catalog objects, and are defined by a model spec instead of an object spec. This builds on the layer split planned in PR 6 (D37 to D39) and is the first slice of it.

**Model spec (D50).** YAML under `specs/<domain>/models/<model>.yaml` (examples in the repo) or saved from the UI to the local store `warehouse/_prism/models/` (drafts and published versions, like D27). Validated by Pydantic in `prism/core/model_spec.py`:
- `model`, `layer` (`base` or `master`), `description`, `owner`
- `inputs`: catalog objects (or other models) by name, each with an alias; the alias is the table name in SQL
- `build`, either `mapping` (primary input, joins with key pairs and join type, filters, target columns as SQL expressions) or `sql` (one SELECT over the aliases). A mapping compiles to SQL; "Edit as SQL" is one-way.
- `key`, `history` (`scd1` for now), `tests` (generated `key_unique`, `key_not_null`, `row_counts`; business rules as SQL boolean expressions over the output, which may now use any SQL expression the engine runs)
- `agent` (optional): the skill, prompt, requirements and rationale the agent produced, kept for review

**The page.** 1 Target (name, layer, description) → 2 Inputs (search the catalog by system, add objects to a tray; each shows columns, key and whether it has loaded data) → 3 Build, in one of three tabs: Visual (joins with suggested key pairs, filters, a column grid), SQL (editor with the aliases and their columns), Ask the agent (pick a skill, write a prompt, Generate: the agent returns requirements, SQL, key and rules for review, and Apply copies them into the spec) → 4 Preview and tests (row counts per input and output, first 50 rows, warnings for unmatched rows, fan-out and duplicate keys, and the test results) → Save draft, Publish, Run locally.

**Local engine (D51).** DuckDB, in memory, runs the model SQL over Arrow tables. Each input is the current state of the object: its datalake rows, latest row per key. An object with no loaded data (for example the `jdbc` tables, which do not run yet) uses a seeded synthetic sample made from its spec, so joins on id columns match; the page labels which inputs are synthetic. SQL must be a single SELECT, checked by DuckDB's parser, and the connection has file and network access turned off. Preview writes nothing. Run locally rebuilds the Iceberg table `base.<model>` (or `master.<model>`) in full, keeps `created_ts` for keys it already had, and records the run. The SQL is kept engine-neutral (standard joins, CASE, COALESCE, window functions) so the Spark engine can run the same spec later; incremental MERGE comes with that engine.

**Agent skills (D52).** A skill is a markdown file under `prism/core/model_skills/` with a name, a title, the layers it fits and the instructions given to the model: conform and join, latest record per key, reconcile two sources, master golden record, and more since D223. The file also says when to use the skill, what it needs, what it gives and an example, and the Build step shows these in a list (D223). The agent gets the inputs' columns, types, keys, descriptions and a few synthetic sample rows, the skill and the prompt. Core runs its SQL on the inputs and sends errors back (at most three tries). Without an LLM connection the page offers the rule-based suggestion (join on matching key and id columns, all columns of the primary input), with a notice.

**Not in this slice.** Master tables are allowed by the spec (`layer: master`, inputs may be models) and are now in scope (D94); mart; column-level lineage (needs `sqlglot`); model runs triggered by input loads; SCD2.

## Release governance: PRISM's gates and the IRIS evidence contract (D78, D82)
Plan only, for after the 12-01 demo. Full design in `docs/release-governance.md`.

The release dashboard is its own product, **IRIS** (IRiS Release Management), in a separate repository owned by Data Operations. PRISM (control plane) and LUMEN (runtime, D79) publish change facts, check results, deployments and run events to it in the versioned evidence contract `iris-evidence/v1`, which is IRIS's public API. IRIS holds the policy: risk tiers, stages, approvals, change requests, promotion decisions, the evidence log, the dashboard and the DORA metrics.

PRISM keeps its own gates:
- **Approve and publish**, with the author never the approver (enforced in core), and Publish to a gated environment only when IRIS reports the release approved there.
- **Data checks**: spec validation, generated and business tests, reconciliation, replay, schema drift, SCD2 integrity, model preview.
- **Data gates**: consumer sign-off for breaking changes through lineage, an SCD2 and backfill plan with Iceberg restore points, classification review, and shadow reconciliation in preprod through LUMEN.
- **Rollback**: previous spec version and, if needed, the recorded table snapshots.

PRISM steps: 1 evidence outbox (works without IRIS); 2 data gates; 3 IRIS sender, gated Publish and rollback.

## Separate runtime and run groups (D79 to D81)
Design only. Full design in `docs/runtime-and-run-groups.md`.

- **PRISM is the control plane; the runtime is a separate project, LUMEN.** PRISM keeps specs, UI, approve and publish, the object registry, run control, SLAs and lineage. LUMEN executes on the right technology per source: Lambda with PyIceberg, Glue or EMR Serverless Spark, AppFlow through CloudFormation, and the local engines.
- **A versioned contract between them**: a run request (items with a `run_id`, the spec by digest, the current load state), run events and a result manifest. PRISM writes run control from the events; LUMEN is stateless. The fields match IRIS's `iris-evidence/v1` `run.event` and `check.result` (D82).
- **One runner codebase, deployed per domain** (D81): units per domain, engine and size, each with its own IAM role, sizing, concurrency, cost tags, alarms and release pin; heavy or sensitive source systems can have their own. Never one deployment for all domains, never one job per spec.
- **Size class per spec** (small, medium, large, isolated): estimated from onboarding, then measured from run history against limits in config; moves are suggested to the owner, never silent. Routing picks the adapter from source type and size class, then the unit, and records why.
- **Run groups**: a person picks small specs in the UI and clubs them into one execution. Each spec keeps its own run row, status, errors, counts, logs, metrics, cost share and SLA.

Steps: 1 contract and adapters inside PRISM; 2 new runtime repository takes the Spark code; 3 Glue and Lambda adapters, then AppFlow, Bulk API and EMR Serverless; 4 run groups (can start on the local adapters after step 1); 5 decide where the local engine lives.

Run groups are built (D91): a group spec edited from forms (Add to run group from an object list, a four-step editor), Run group now on the Local or Spark engine with a row per member and a roll-up, Rerun failed members, and Publish to domain repo with a `prism-run-group/v1` job config and one Glue job per group pinned to LUMEN. Publishing an object keeps its groups' job configs in step, and publishing a group keeps its members' own jobs in step; every failed PR check says why (D92).

## AWS integration: domain repositories, LUMEN library, IRIS (D83)
Design only. Full plan in `docs/aws-integration.md`.

- **PRISM is the pipeline studio.** It generates specs and job configuration into a `prism/` folder and opens a pull request in each domain's own repository through a GitHub App, as the signed-in person. It never deploys or runs anything in AWS and receives nothing from LUMEN.
- **LUMEN is a versioned library** (CodeArtifact package, Glue wheel in S3, Lambda and stream images in ECR, CDK building blocks); each domain repository pins a version and upgrades by pull request.
- **IRIS takes over the release path** after dev: the domain pipeline asks it before preprod and prod.
- **Future state:** Control-M runs the jobs from generated definitions, and a central control service (DynamoDB behind an API) tracks tasks, data intervals and completeness watermarks so daily, intraday, micro-batch and streaming tasks depend on each other through one readiness call, with SLAs as freshness objectives.

Next: the end-to-end demo: PRISM opens the domain PR, the domain deploys a job using LUMEN and runs it in AWS dev, IRIS takes one deployment through.

## Domain repositories and Jira and Confluence context (D84, D85)
Design only.

- **Repositories on the domain page (D84).** The New domain wizard and the domain page take one or more repository links per domain (URL, base branch, optionally the source systems each serves, one marked default). Publishing to a domain repository (D83) uses the source system's repository, else the default.
- **Drafting context from Jira and Confluence (D85).** The onboarding wizard and the model designer take a Jira story key and optional Confluence page links. Core reads them read-only through the organisation's Jira and Confluence MCP servers and adds them to the AI draft as context: column descriptions, the key, business tests from acceptance criteria (saved as `to_confirm`, as in D29), cadence and SLA. The Jira key is stored on the spec (`work_items`), goes into the branch, PR title and `change.proposed`, and IRIS can pull a release's scope and acceptance criteria from Jira the same way.

## Publish to domain repo (D86, D87)
Built for the end-to-end demo. Full design in `docs/domain-repo-publish.md`.

- **Repository links on the domain (D84)**: New domain and Edit domain link one or more GitHub repositories, one default, others taking the source systems they list, each with its base branch, layout and LUMEN release.
- **Publish to domain repo** on the object page: a preview of the files (spec, `prism-job/v1` job config, `prism.lock`, CloudFormation template, starter deploy files) compared with the base branch, then one pull request per spec version, opened with the person's token.
- **Status on the object page**: open with its checks, merged with the deploy run, closed; a newer live version is flagged.
- **The domain repository deploys (D87)**: by default an AWS CodePipeline on the base branch runs PRISM's CodeBuild buildspec, which uploads specs and job configs and deploys one stack per job with one shared parameter file; a link can use GitHub Actions with OIDC instead. PRISM never deploys or runs anything in AWS.
- **Pull request checks (D87)**: a GitHub Actions workflow with no AWS access checks digests, `prism.lock` and templates, runs cfn-lint and LUMEN's data tests on fixtures, and writes `iris-evidence/v1` results.

- **Lambda staging, Glue datalake (D97)**: `lambda_glue_split` for Qlik CDC (and file) objects: the orchestrator (Control-M through `lumen-launch`) starts a Lambda that looks in the landing bucket and loads staging, or exits when there is nothing new; small batches go on to the datalake on the same Lambda, heavy ones to a Glue job. Needs a LUMEN release that runs it (proposed 0.3.0).
- **How the Lambda starts (D113)**: per object, on the object page. The default is the orchestrator, which needs no S3 or EventBridge notifications. "A new landing file starts it" adds the EventBridge file-arrival rule and catch-up schedule, and sends Lambda and Glue failures to an SNS topic (`AlertTopicArn`) that the operations team watches; the pull request check fails when that topic is missing.

Next: the demo domain repository and AWS dev account, LUMEN's first release, then the GitHub App of D83.

## LUMEN capability catalogue (D90)
Design only. Full design in `docs/lumen-capability-catalogue.md`.

- **PRISM never calls LUMEN.** Each domain repository link pins a LUMEN release, which goes into `prism.lock` and every job config.
- **Per-job release (D96, built)**: the link's release is the domain's default; an object's own job or a run group can be pinned to another release from its page. `prism.lock` lists the pins, and every publish moves the jobs that follow the default, so the check never sees a job left on an old release.
- **Every LUMEN release publishes a manifest**, `lumen-release.json` (`lumen-release/v1`), next to its wheel in S3 or CodeArtifact: version, release notes, the spec schema versions it reads, and its runners, load patterns and source types, each with a JSON Schema for its options.
- **PRISM reads the manifest of the pinned release** to fill the engine, adapter, load pattern and source type choices; to render option forms from the schemas, so a new LUMEN adapter appears in the spec editor with no PRISM code change; to list releases on the domain link; to block Publish when a spec needs a capability the pinned release lacks, naming the release that has it; and to show "new in X" upgrade hints.
- **Spec schema versions**: new spec features bump `prism-spec`'s minor, a spec needs only the highest version among the features it uses, and LUMEN declares the versions it reads.
- **Fetched and cached**: index on a TTL, manifests cached for good once their digest matches; offline, the cache, then a bundled manifest that the demo and tests use and every screen labels.
- **Fits the existing design**: routing rules stay in config and skip adapters the pinned release lacks; runner limits are ceilings for size classes; the pull request check compares the job config's needs with the manifest inside the installed LUMEN (`PRISM-BUNDLE-03`); capability checks and upgrades go to IRIS as evidence.

Steps: 1 bundled catalogue replaces the hard-coded lists, no behaviour change; 2 Settings > LUMEN releases and the release list on the link; 3 Publish gate and job config fields; 4 option forms and `options` in the spec (needs `jsonschema`, to approve); 5 upgrade hints and the Upgrade LUMEN pull request; 6 templates published by LUMEN for new runners.

## Complex master workflows (D94, D95)
Design only. Full design in `docs/master-workflows.md`, from a scan of a real multi-step master job (its names kept out of the repo). Master is in scope; mart will follow on the same model spec.

- **Multi-step model** (one job): a model spec with `build.mode: steps` is a graph of named steps, typed (`latest_per_key`, `derive`, `join` with ranges, `pivot`, `aggregate`, `union`) or one `SELECT`. Inputs say how they are read (`current`, `history`, `changes`); typed `params` and built-ins are bound by the engine; the load is declared (`merge`, `full` or `append`, record hash change detection, `when_no_rows`, partitioning). LUMEN runs the steps as temporary views in one session, with optional checkpoints for restart.
- **Write, audit, publish**: each model run writes to an Iceberg branch, is audited there, and only a passing run fast-forwards `main`; a workflow can publish all its tables together at the end.
- **No processed flags**: consumers read the change list of a table (D187), and keep their place on their own table (D192), instead of flags updated in the producer's table.
- **Workflow** (across jobs): nodes for objects, run groups, models, waits for inputs, control gates, branches, publish, notifications and existing jobs, with dependencies (some derived from model inputs), params, retries, a failure policy, and conditions in one small checked expression language. Restart reruns the failed node and its dependants; backfill runs one business date at a time.
- **Publish to Control-M**: `prism-model/v1` (one Glue job per model) and `prism-workflow/v1`, rendered as one launcher parameter file per node plus a Control-M Jobs-as-Code folder whose jobs call the existing launcher, deployed by the domain pipeline. PRISM never orders or starts anything.
- **The Control-M launcher moves into LUMEN** (D95) as `lumen-launch`: same INI contract and a drop-in for today's script, with explicit `${VAR}` references, business date and run key, attach on rerun, stop on kill, clearer exit codes and run records in the control tables. PRISM generates one INI fragment per published job.
- **UI**: a Steps mode in the model designer with preview per step and column lineage (`sqlglot`, approved); Import existing job, where an agent skill turns a legacy script into steps and lists its risks as questions; a Workflows page with a canvas editor, local runs and Publish.

Steps: 1 multi-step models, local run and local WAP; 2 Import existing job; 3 model publish and LUMEN's model runner with WAP; 4 workflows in PRISM; 5 workflow publish to Control-M with `lumen-launch`; 6 restart, checkpoints and consumer positions; 7 mart.

## Engine choice, Athena steps and nested JSON feeds (D103)

Design only. Full design in `docs/engine-choice-and-athena-steps.md`.

- **Engine per object and per run group**: CDC objects (Qlik and DMS) choose Auto, Lambda, Lambda then Spark when heavy (Glue or EMR Serverless as the Spark side), Glue or EMR Serverless, in the Runtime panel. It is approved with the draft but written to the job config, so the spec stays engine-free (D90). Auto keeps D97's routing; every Lambda choice hands a batch over its limits to Spark.
- **One engine per run group**: a group is one job and one engine session; members may mix source types, not engines. A mixed set becomes a workflow with one node per engine (D94). The split pattern is the one exception: staging on each member's own Lambda, the datalake grouped on Spark.
- **Athena steps**: a model step can say `compute: athena`; Athena steps run first, as CTAS or UNLOAD into run-named scratch tables, from `lumen-launch` so no Spark workers wait; Spark runs the rest and the load. Scratch tables are reused on restart, dropped after publish and swept by retention and a lifecycle rule; bytes scanned and cost are recorded per step.
- **Nested JSON feeds (MDM)**: a `file_json` source lands raw JSON with a hash, drops unchanged entities, and a declared `flatten` makes an entity table, child tables (synchronised per parent) and an optional long attribute table, compiled to Spark or to Athena. Undeclared attributes are reported as drift. Built in D178 with the file split before any engine reads it, `child_tables` in place of `flatten`, and no long table (`docs/json-files.md`).

Steps: 1 engine setting and EMR templates; 2 run group engines; 3 Athena steps on models; 4 JSON feeds; 5 the matching LUMEN releases.

## Salesforce ingestion (D107, D110, D111, D112, D120, D121, D122, D123, D124)

Design, except the connection and object import (D110), Sign in with Salesforce (D111), AppFlow (D112), local pulls through the Bulk API and the REST API (D120) and a local Pub/Sub listen window (D121), which are built. Full design in `docs/salesforce-ingestion.md`.

- **Connection and object import (D110, built)**: the system's Connection and objects tab signs in with OAuth (client credentials or JWT bearer recommended; refresh token; username-password as a retiring fallback), lists the org's objects and drafts specs from each describe. The secret is one JSON document, in `.env` locally and in Secrets Manager in AWS, named by the job config. A demo org works with no network.
- **Sign in with Salesforce (D111, built)**: the default flow; type the org URL, sign in on the org's login page in a window (web server flow with PKCE), and PRISM keeps the refresh token, encrypted in its own store with the key outside the repo. PRISM never writes to AWS: the deployment puts each environment's secret in Secrets Manager (designed; a connections stack per domain repository is the next slice). The runtime uses the refresh-token grant for REST and Bulk. A refresh token the app rotates is used from then on and saved with the connection, and sign-ins are serialised (D122).

- **Bulk API 2.0**: three LUMEN steps (submit, poll and download, load) on a `SystemModstamp` window with a small overlap, recorded in the control table at each status. Results are paged by locator into landing, the load is D97's split, and the window advances only after the load succeeds. First loads and catch-ups run as date slices.
- **Deletes per object**: `query_all` (`IsDeleted`, 15-day Recycle Bin), `key_compare` (Id-only extract against current keys, with a guard) or `none`, offered from the object's describe.
- **Pub/Sub API CDC**: an always-on Fargate subscriber per object writes files every few minutes and checkpoints the replay id. An hourly load applies partial updates, a Bulk initial load runs once, and an optional nightly Bulk reconcile catches misses. Alerts are declared per object.
- **Orchestration**: Control-M by default (submit, cyclic poll, load through `lumen-launch`); Step Functions optional per object or run group, monitored from Control-M by BMC's plug-in or by `lumen-launch target = step_functions`.

- **Local pulls (D120, built)**: Run now on a `bulk_api` or `rest_api` object pulls its records from the org with the saved connection (a Bulk API 2.0 query job, or REST query pages), on the `SystemModstamp` window with a 10-minute overlap, writes them to landing and loads staging and datalake; deletes through `queryAll`/`IsDeleted` or an Id comparison. The demo org runs the same path. A Bulk read that falls short of the job's record count loads nothing, and imports state the exact `SELECT COUNT()` (D123).
- **Onboarding from the org (D124, built)**: New object picks the Salesforce object from the org and drafts it from the describe, full first pull then changes, or full every run; the objects list loads on request and pages; a source system can hold several named connections, one per object.
- **Pub/Sub listen window (D121, built)**: Run now on a `pubsub_api` object listens to its change event channel for 2 or 5 minutes over gRPC (optional extra `salesforce-pubsub`), reads the changed records again by Id and loads them, closes deletes, and keeps the replay id. Test steps for a Developer Edition org in `docs/salesforce-ingestion.md`.
- **AppFlow (D112, built)**: `api: appflow` objects get a generated `AWS::AppFlow::Flow` in their stack (scheduled incremental or on-demand full, initial and keys flows where needed), AppFlow writes to landing, and a finished flow run starts D97's split load, one execution at a time in data-pull order. Runs locally on simulated AppFlow output. Design in `docs/salesforce-appflow.md`.

Steps: 1 spec fields, describe-driven onboarding (done: D110), synthetic files and local runs; 2 publish (job config, Control-M jobs, alarms); 3 subscriber stack; 4 Step Functions option; 5 the matching LUMEN releases (proposed: 0.4.0 Bulk, 0.5.0 Pub/Sub; Control-M jobs wait on `lumen-launch`).

## REST API ingestion (D176)

Steps 1 and 2 are built (D177); publishing and AWS are design only. Full design in `docs/rest-api-ingestion.md`.

- **One source type for any JSON API**: sign-in, paging and date filter are settings on the spec, and the host and secret stay in the connection.
- **Runtime**: a Lambda pulls page by page into landing and can continue over several calls; D97's split loads, on Glue when the batch is heavy. Control-M starts it.
- **Onboarding without documents**: paste a curl command or a sample response, get a draft, and check it with small real calls.
- **Locally**: Run now against a stand-in API or a real one.

Steps: 1 spec fields, connector, stand-in API and local run (done: D177); 2 onboarding from curl or a sample (done: D177); 3 publish; 4 the LUMEN release and a first AWS run; 5 child tables, OpenAPI files and other sign-ins when needed. Steps 1 and 2 need nothing from AWS or LUMEN.

## Moving to another organisation's repo
1. Run `make scrub` and fix everything it reports.
2. Copy only the final code, not the history: `git archive --format=tar HEAD | tar -x -C ../prism-import`
3. In the new location: `git init`, set the work identity, one commit ("Initial import: PRISM prototype"), push.
4. Set config to the new organisation's names (landing column names, warehouse path, LLM provider, spec store mode) and re-run `make test`.

## Open decisions
| Item | Default |
| --- | --- |
| Where Spark runs | Docker locally; a cloud sandbox if Docker is unavailable |
| LLM access on this machine | Anthropic API key or a personal Bedrock account, via config |
| Upserts in SDP | SDP for staging and datalake; plain PySpark MERGE for base if needed |
| Postgres | Docker; SQLite through the same models if Docker is unavailable |
| Editor dependencies | React Hook Form, TanStack Table, openapi-typescript; approve before adding |
| Raw YAML editing in the UI | Read-only YAML preview; edit YAML in Git or through the MCP server |
| Spec store for the demo | `local_git`; `github_pr` available behind config |
| Nullable columns in the key | Treat the key as null-safe (nulls hashed as blanks) and apply `key_not_null` to the key as a whole; the editor warns when a key column has nulls in the sample |
| Approver identity with no logins | Display name from an env var, stored on `spec_version` |
| Release governance | IRIS product (D82); PRISM publishes `iris-evidence/v1` and keeps its own gates (`docs/release-governance.md`) |
| Publish to domain repo | Domain links with CloudFormation per job (D86); CodePipeline deploy by default, PR checks in GitHub Actions (D87); PAT for the demo, the GitHub App of D83 later |
| Runtime and run groups | Design in `docs/runtime-and-run-groups.md` (D79 to D81), partly replaced by D83; run groups built (D91) |
| AWS integration | `docs/aws-integration.md` (D83): PRISM opens domain PRs, LUMEN is a library, IRIS gates releases; control service and Control-M are future state |
| LUMEN capabilities | Read from each release's `lumen-release.json`, bundled manifest offline (D90, `docs/lumen-capability-catalogue.md`); store S3 or CodeArtifact to confirm |
| Complex master workflows | Multi-step models with write-audit-publish, workflows rendered for Control-M, launcher moved into LUMEN as `lumen-launch` (D94, D95, `docs/master-workflows.md`) |
| Engine choice and Athena steps | Engine per object or run group as a runtime setting, one engine per run group, `compute: athena` steps with run-named scratch tables, declared JSON flatten (D103, `docs/engine-choice-and-athena-steps.md`) |
| Salesforce ingestion | Bulk API windows in three steps with per-object deletes, Pub/Sub CDC on a Fargate subscriber with optional nightly reconcile, Control-M by default and Step Functions optional (D107, `docs/salesforce-ingestion.md`); objects imported from a live connection (D110); Sign in with Salesforce and encrypted secrets (D111); AppFlow flows generated and loaded (D112, `docs/salesforce-appflow.md`); Bulk API and REST API records pulled on Run now (D120); Pub/Sub listened to for a short window (D121) |
| JSON files | Large files split into parts with only new and changed records, child tables for nested lists, onboarding from a sample; the AWS step waits for LUMEN (D178, `docs/json-files.md`) |
| Standard columns | One fixed set in every table, shown and named on Settings > Standards; a column can stay in staging only (D182) |
| REST API ingestion | One `rest_api` source type; Lambda pulls and D97's split loads; settings for sign-in, paging and date filter; onboarding from a curl command or sample (D176, `docs/rest-api-ingestion.md`); connection, onboarding and Run now are built (D177) |
