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
| Landing, staging, datalake, base | Master and mart |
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

A schema change shows as a banner on the object page with the new column, its impact and the proposed spec diff. Accept opens the spec editor with the change applied as a draft. "Ask PRISM" chat is a stretch goal.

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

## Next: LLM settings, navigation that scales, and designed base models
Planned after the demo. Nothing here changes the demo path. Decisions D30 to D39.

### Settings page for the LLM connection (D30, D31, D36)
A Settings page (sidebar footer, route `#/settings/llm`) sets up how PRISM reaches Claude, so the organisation laptop can use Bedrock with an AWS profile without editing files. Bedrock is the main case: some organisations have no Anthropic API key at all and reach Claude only through Bedrock, signing in with AWS IAM Identity Center (SSO) through a start URL. So the Bedrock settings are SSO-first, and the API key fields appear only when the provider is `anthropic`.

| Field | Anthropic | Bedrock | Stored in |
| --- | --- | --- | --- |
| Provider | yes | yes | `settings.local.yaml` |
| Model id | default `claude-opus-5-5` | default `anthropic.claude-opus-5-5`; free text, because Bedrock ids differ per region and account (for example inference profile ids) | `settings.local.yaml` |
| Effort, timeout | yes | yes | `settings.local.yaml` |
| Region | no | required; a list of common regions plus free text; prefilled from the profile's `region` when it has one | `settings.local.yaml` |
| AWS profile | no | picked from the profiles in the AWS config and credentials files (SSO profiles marked as such), typed, or created from the SSO fields below | `settings.local.yaml`, profile name only (a profile name is not a secret, but it is local and personal, so it never goes in the repo) |
| SSO start URL, SSO region, account id, role name | no | only when creating a new SSO profile; shown read-only for an existing SSO profile, with the account id masked | The AWS config file on this machine (`~/.aws/config`), never PRISM's files or the repo |
| API key | write-only field; shown afterwards as "set, ends in ...a1b2" | no | `.env`, under the env var named by `api_key_env` |

**Where settings persist.** Core reads, lowest to highest precedence:
1. Built-in defaults (`prism/core/llm.py`)
2. `config.example.yaml` (committed)
3. `config.yaml` (gitignored, hand-edited; core never rewrites it, so its comments survive)
4. `settings.local.yaml` at the repo root (gitignored; written only by the Settings page)
5. Environment variables (`PRISM_LLM_PROVIDER`, `PRISM_LLM_MODEL`, `PRISM_LLM_REGION`, `PRISM_AWS_PROFILE`)

Every field on the page shows where its current value comes from ("default", "config.yaml", "saved here", "environment variable PRISM_LLM_REGION"). A field set by an environment variable is read-only on the page, with a note saying which variable to change. "Reset to config.yaml" deletes the field from `settings.local.yaml`. The file sits outside `warehouse/`, so "Reset local data" keeps it. `make scrub` checks that it is not tracked.

**Bedrock with SSO.** The Bedrock section has three parts:
1. **Profile.** Pick an existing profile, or "Create SSO profile": a session name, SSO start URL (placeholder `https://<your-sso-portal>/start`), SSO region, account id, role name and default region. PRISM shows the exact block it will add to the AWS config file (an `[sso-session <name>]` section and a `[profile <name>]` section that uses it, the same layout `aws configure sso` writes) and adds it only after the person confirms. It never edits or removes existing profiles; a profile name that already exists is refused. People who prefer the AWS CLI can run `aws configure sso` themselves and then pick the profile.
2. **Sign in with SSO.** The button runs `aws sso login --profile <name>` (AWS CLI v2) in the background, which opens the browser for the person to approve the device code; the page shows the code and waits for the login to finish. If the AWS CLI is not installed, the page shows the command to run and the AWS CLI install link instead. PRISM never sees the person's password or the SSO tokens.
3. **Session status.** PRISM reads only the expiry time from the matching SSO token cache entry (by session name or start URL) and shows "Signed in, expires in 6 h 12 min", "Session expired: sign in again" or "Not signed in". The top bar pill uses the same status, so an expired session is visible before a Draft with AI fails.
Account ids, start URLs and role names are organisation details: they stay in the AWS config file on the machine, are never written to `settings.local.yaml`, logs or the repo, and the API returns the account id masked.

**Secrets.** The page never reads a secret back. The API key is sent once over the local connection, written to `.env` (created if missing, other lines kept), set in the running process, and only its last four characters and whether it is set are returned. AWS credentials are never entered in PRISM: the profile points at the AWS files or SSO cache, and the SDK resolves them. API responses, logs and error messages never include keys, tokens, account ids or role ARNs. Saving is refused unless the request comes from the same machine (`prism serve` binds 127.0.0.1), and a config switch `settings.ui_editable: false` makes the page read-only for managed set-ups where config comes from elsewhere.

**Test connection.** `POST /api/settings/llm/test` takes the saved settings, or the unsaved form values so a person can test before saving, and runs these steps, stopping at the first failure:
1. SDK installed (the right extra for the provider)
2. Credentials found: for `anthropic`, the API key is set; for `bedrock`, the profile exists, its SSO session is valid (an expired or missing session offers the Sign in with SSO button) and it resolves to role credentials
3. One small Messages call (a few tokens, "reply with OK") to the chosen model and region
Each step reports ok or a reason a person can act on, using the messages `llm.py` already maps (rejected credentials, model not found in this region, rate limited, network error or timeout). The result (time, outcome, latency, model) is kept in `settings.local.yaml` and shown as a status pill in the top bar ("AI: connected", "AI: not set up", "AI: last test failed"), linking to the page. The wizard's Draft with AI uses the same status.

**Core and API.** `prism/core/settings_store.py` reads and writes `settings.local.yaml` and the `.env` key, and returns each field with its source; `llm.load_llm_settings` layers it in. Settings are read on every call, so saving takes effect without a restart. Routes (thin): `GET /api/settings/llm`, `PUT /api/settings/llm`, `DELETE /api/settings/llm/{field}`, `POST /api/settings/llm/test`, `GET /api/settings/llm/aws-profiles` (profile names, kind (SSO or static), regions and SSO session expiry; read with the standard library's `configparser` and `json`, so no new dependency), `POST /api/settings/llm/aws-profiles` (create an SSO profile after confirmation), `POST /api/settings/llm/sso-login` and `GET /api/settings/llm/sso-login/{id}` (start the AWS CLI login as a job and report its device code and progress).

**Tests.** Precedence across the five layers; env-locked fields; the key is written to `.env` without touching other lines and is never in any response; profile listing from fixture AWS files under a temp `HOME`, including SSO profiles and `sso-session` sections; creating an SSO profile appends exactly the shown block and refuses an existing name; session status from fixture token cache files (valid, expired, missing) without returning any token; the SSO login job with the AWS CLI faked (success, cancelled, CLI missing); test-connection steps with the SDK client faked for each failure; refusal of non-local writes; Vitest for the form (provider switch shows the right fields, API key only for `anthropic`, SSO fields only when creating a profile, source labels, masked key, status pill).

### Navigation that scales (D32 to D35)
A domain can hold several source systems of very different shapes. The example used for planning, with generic names:

| Source system | Connector | Objects |
| --- | --- | --- |
| `adyen` | `file_csv` | 3 report files |
| `jdbc_extract_system` | `jdbc` | about 69 tables |
| `eft_files` | `file_csv`, full load | 16 files |
| `cdc_feed` | `cdc` | 1 change file |

A flat sidebar of about 90 objects does not work. The hierarchy is **domain, then source system, then object**, everywhere: sidebar, routes, breadcrumbs, search results and the spec folders.

**Sidebar.** A domain switcher at the top (most people work in one domain). Under it, the domain's source systems, each with its connector icon, object count and a health dot (red when a run failed, amber when a schema change is waiting or a draft needs review). Then up to five recent objects, kept in the browser. Objects are never listed in full in the sidebar. Settings and the AI status sit in the footer.

**Routes and breadcrumbs.**
- `#/domains/:domain` domain page
- `#/domains/:domain/sources/:system` source system page (tabs: Objects, Runs, Drafts, Settings)
- `#/objects/:domain/:object/:tab` object page, unchanged so existing links keep working; its breadcrumb is Domain / Source system / Object / Tab, with the system read from the object's spec.
Filters and search on list pages live in the query string, so a filtered view can be bookmarked or shared.

**Domain page.** KPI cards for the whole domain (objects, healthy, failed, waiting schema changes, open drafts). A source systems table: name, connector, objects, last run, health, open drafts, freshness tier. A "Needs attention" list across all systems (failed runs, failed tests, waiting schema changes, drafts awaiting approval), so the domain owner can triage without opening each system.

**Source system page.** A header with connector, landing location or connection reference, and owner. The Objects tab is a searchable, filterable table (TanStack Table, already in the app): object, group, load mode, status, last run, rows loaded, tests passed out of total, waiting schema changes, spec version, draft state. Filters: status (healthy, failed, schema change, never run, draft open), load mode (incremental, full), group, connector-specific fields (source schema for `jdbc`). Sorting, column visibility and client-side paging are enough for hundreds of rows. Multi-select enables bulk actions: Run selected (local/dev only, one after another as jobs) and Open drafts. Runs and Drafts tabs list those for the system. The Settings tab edits the source system through the existing draft, approve and publish path.

**Search and command palette.** Ctrl+K (Cmd+K on macOS) opens a palette that finds domains, source systems, objects and columns, plus actions (Onboard a source, Bulk onboard, Settings, Run object). It calls `GET /api/search?q=` in core, the same function the MCP tool `search_catalog` will use. A search box on the domain page uses the same endpoint. The palette needs the `cmdk` package (the base of shadcn/ui's Command component); to approve before adding, otherwise a small hand-built palette on the existing Radix primitives.

**Connector types in the model (D33).** `connector` becomes `file_csv | jdbc | cdc` on the source system and the object spec. The object's `source` block becomes a union chosen by `connector`, validated by Pydantic:
- `file_csv`: `location`, `file_pattern` (today's fields)
- `jdbc`: `source_schema`, `source_table`, `extract` (`full`, or `incremental` with a `watermark_column`); the connection lives on the source system as `connection_ref`, the name of an env var or secret, never a URL with credentials
- `cdc`: `location`, `file_pattern`, `op_column` with the values that mean insert, update and delete, `sequence_column` for ordering; these map onto the landing column `op_type`, and base applies deletes in the MERGE
Objects gain an optional `group` (for example the source schema, or a business area) and `tags`, which the source system page filters on. Existing specs validate unchanged.

**Spec folders (D34).** Specs move to `specs/<domain>/<system>/<object>.yaml`, with `_domain.yaml` staying at the domain level. Sixty-nine files in one folder next to everything else is hard to review in Git. The loader reads both layouts during the move, and object names stay unique per domain, so routes and table names do not change.

**Bulk onboarding (D35).** One wizard, one review screen, any number of objects:
1. Pick the domain and source system.
2. Bring the objects: for `jdbc`, upload a column metadata export (one row per table and column: schema, table, column, type, nullable, primary key position, the shape of `information_schema.columns`) and pick tables from it, with search and select-all; for files, drop several sample CSVs at once and match each to an object name.
3. PRISM drafts every object with the rule-based drafter. Database metadata already has types and primary keys, so `jdbc` drafts need no profiling. Draft with AI stays per object, because one model call per table for 69 tables is slow and costly.
4. A batch review grid: one row per draft with status (valid, warnings, needs a key, invalid), key, column count and change class. Open any row in the spec editor. Fix in bulk where it is safe (owner, tier, load mode, group).
5. Approve selected (only valid drafts), then Publish selected. Each object is still its own spec, draft and version.
Drafts from one batch share a `batch_label`, so they can be found together on the Drafts tab.

**What runs in the prototype.** Navigation, connector types, spec folders and bulk onboarding all work from specs and synthetic data. Running `jdbc` and `cdc` objects end to end needs engine work (reading from a database, applying deletes), which is outside today's prototype scope; until then Run now is offered only for `file_csv`, and the other connectors show "Run not available yet". Synthetic fixtures under `data/synthetic/`: a metadata export with 69 generated tables, 16 small full-load files, and one CDC change file with inserts, updates and deletes.

**Tests.** Spec model: each connector variant validates, wrong fields for a connector are rejected, old specs still load; loader reads both folder layouts; `catalog` summaries per domain and source system and the search function; bulk drafting from the metadata fixture (69 drafts, keys from primary keys, invalid rows reported); Vitest for the sidebar, breadcrumbs, the objects table filters and the batch review grid; the Playwright smoke test extended to open a source system page and filter it.

### Onboarding ends at the datalake; base and master are designed (D37 to D39)
In practice a delivered file is loaded as it is into the datalake, and base is built separately: one base table may join several files from the same source system (for example two or three Adyen reports), or objects from other source systems and other domains, using mapping rules or SQL. Master is built the same way on top of base. Today one spec carries a file all the way to base, which only fits the one-file, one-table case.

**Layer model (D37).**
| Layer | Built from | Defined by | Built by |
| --- | --- | --- | --- |
| Landing, staging, datalake | One delivered file or table | The source object spec (today's spec without the `base` part) | The onboarding wizard or bulk onboarding |
| Base | One or more datalake objects, from any source system or domain | A model spec | The model designer |
| Master | Base models | A model spec | The model designer |

The object spec keeps everything up to the datalake: columns, types, key (used for datalake checks and de-duplication), tests and schema-change policy. Its `base` block moves to model specs. For the simple case, onboarding can still offer "Also create a 1:1 base model", which writes a model spec with one input and a straight column mapping, so today's demo path (file to base in one run) keeps working. Existing specs with a `base` block load as a source spec plus a generated 1:1 model.

Master is out of scope in CLAUDE.md today; the model spec covers it with one word (`layer: master`), and building master tables needs the person's go-ahead as a scope change.

**Model spec (D38).** YAML under `specs/<domain>/models/<model>.yaml`, validated by Pydantic like every spec:
- `model`, `layer` (`base` or `master`), owner, description
- `inputs`: catalog objects by reference (`<domain>.<object>`, with the layer), each with an alias; inputs from other domains are allowed and show as cross-domain lineage
- `build`, one of:
  - `mapping` (rule-based): a primary input; joins (input, join type, key pairs); filters; target columns, each from a source column or a simple expression (cast, trim, coalesce, case, concatenation), with type and description
  - `sql`: one SELECT statement that names the inputs by alias; no DDL or DML, checked by parsing
- `key`, `history` (`scd1` or `scd2`), dedupe, and the base audit columns from CLAUDE.md
- `tests`: generated (key unique and not null, required not null, row counts against the primary input) and business rules
- `trigger`: run after any input loads (default), or on demand

A mapping can be turned into SQL ("Edit as SQL"), but not back, so people can start with the form and drop to SQL when a rule gets complicated. Column-level lineage comes from the mapping directly, and from the parsed SQL for `sql` models.

**Model designer (UI).** Its own entry ("Design a model") beside "Onboard a source", with its own route `#/models/:domain/:model/:tab`:
1. **Target:** layer (base or master), name, owner, description.
2. **Select inputs (catalog checkout).** Browse or search the catalog by domain, source system and layer, and add objects to a selection tray, the way items go into a cart. The tray shows each picked object's columns, key, row count and last load, and allows removing items. "Continue with N objects" moves on.
3. **Build.** Mapping mode: join builder (pick two inputs, PRISM suggests key pairs from matching column names and types, pick the join type), filters, and a target column grid. SQL mode: an editor (Monaco, already planned) with the input aliases and their columns for autocomplete. "Draft with AI" suggests joins, mappings or SQL from the inputs' specs and a sentence of intent, as a draft to review.
4. **Preview:** first 50 rows, row counts per input and output, and join warnings: rows multiplied by a join (fan-out), input rows with no match, key duplicates in the output.
5. **Key, history and tests:** the key must be unique on the preview; generated tests are on by default; business rules as SQL boolean expressions.
6. **Approve and publish**, through the same draft lifecycle as source specs (D27), then Run.

**Navigation impact.** The domain page and sidebar get two groups: Sources (source systems, then objects, which end at the datalake) and Models (base, then master). A source object's page loses its Base tab and gains "Used by", listing the models that read it. A model's page has Spec, Inputs, Lineage, Runs, Tests and Data tabs; its breadcrumb is Domain / Models / Model. When an input loads new data, its models show "Inputs changed since the last run".

**Business rules run (D39).** Today a business test runs only when its name is in the engine's registry of hand-written checks (`batch_balances_to_payout`); any other rule, including every rule the AI drafts, is reported as "not implemented yet; skipped". That is why the AI's rules show on the Tests tab but do not affect a run. The fix: every business rule is a SQL boolean expression, evaluated row by row over the layer it belongs to (datalake for source objects, the model's output for models); rows where it is false are failures, with up to five sample rows. A rule that does not parse or names an unknown column fails validation in the editor, so it cannot be published. `to_confirm` rules still warn instead of blocking (D21). Running SQL over the local Iceberg tables needs a SQL engine: DuckDB (reads the PyIceberg tables through Arrow) is proposed for the local engine, with Spark SQL in the Spark engine later; `sqlglot` is proposed for parsing SQL rules and `sql` models for validation and column lineage. Both are new dependencies to approve. This fix is small and can come first, ahead of the model designer.

**Tests.** Model spec validation (mapping and SQL variants, unknown inputs and columns, SQL that is not a single SELECT); 1:1 model generated from an existing spec gives the same base table as today; mapping to SQL conversion; join warnings on fixture data that fans out and has orphans; business rules evaluated on the datalake and on model output, with failing samples; Vitest for the selection tray, join builder and preview warnings; a second synthetic Adyen report so a two-input base model can be demoed.

### Order of work
Each slice is one pull request with tests:
1. Business rules run as SQL, so AI-drafted rules count in test runs (D39). Small, and fixes what people see today.
2. Settings page, Bedrock SSO first (D30, D31, D36).
3. Navigation over today's data: sidebar, routes, breadcrumbs, domain page, source system page, search endpoint and palette (D32).
4. Layer split: source specs end at the datalake; 1:1 base models generated for existing specs (D37).
5. Model designer for base: catalog checkout, mapping and SQL modes, preview, tests, publish (D38).
6. Connector types and spec folders, with the synthetic fixtures (D33, D34).
7. Bulk onboarding (D35).
8. Later, needing a scope decision: master models; engine support for `jdbc` and `cdc`.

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
| Where UI-edited LLM settings live | `settings.local.yaml` (gitignored) layered over `config.yaml`; the alternative is writing `config.yaml` directly (D30) |
| Storing the API key from the UI | Write-only, into `.env`; an OS keychain later would need the `keyring` package (D31). Not needed where Bedrock with SSO is the only route |
| Base built from several objects | Model specs with mapping or SQL; onboarding ends at the datalake (D37, D38) |
| Master | Covered by the model spec; building it is a scope change to agree first |
| Running SQL rules and `sql` models locally | DuckDB and `sqlglot`, to approve before adding (D39) |
| SSO sign-in | Unsure whether the AWS CLI is allowed on the organisation laptop. Run the AWS CLI's `aws sso login`; a built-in device flow would need `boto3`'s SSO OIDC client and more code (D36) |
| Command palette | `cmdk`, to approve before adding (D32) |
| `jdbc` and `cdc` runs | Specs, navigation and onboarding only; engine support is a scope change to agree first |
