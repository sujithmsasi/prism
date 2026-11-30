# PRISM prototype plan

Goal: in four weeks, prove that one declarative spec takes an Adyen Settlement details CSV from landing to base, tested, reconciled and visible, with an AI agent drafting the spec.

## Demo story (about five minutes)
1. Open PRISM. The `finance_accounting` domain shows its objects, health and lineage.
2. Upload a sample Settlement details CSV. The onboard agent profiles it and drafts the spec: columns, types, key, freshness tier, DQ rules.
3. Review the draft side by side and approve it. It becomes a pull request.
4. Run it: staging → datalake → base. Generated tests and reconciliation pass, including "every batch balances to its payout".
5. Re-send the file with an extra column. PRISM flags the schema change before the lake, shows what it affects, and proposes the spec update.

## Scope
| In the prototype | Out (later) |
| --- | --- |
| `finance_accounting` domain | Other domains |
| Adyen Settlement details report, CSV | Other Adyen reports |
| File connector (local folder, S3 prefix later) | API, CDC and event connectors |
| Landing, staging, datalake, base | Master and mart |
| End-of-day tier | Intraday and near real-time |
| Generated tests, reconciliation, schema-change check | Full DQ rule library |
| React UI, FastAPI, MCP server, one onboard agent | More agents |
| Synthetic data only | Real files, production access |

## Architecture
One Python core holds all logic. Three thin front ends sit on it:
- React UI → FastAPI → core
- Claude Code → MCP server → core
- Onboard agent (Strands, Claude via Bedrock or the Anthropic API) → MCP server → core

Core writes specs to Git, publishes them to the metadata database on merge, and drives the engine (Spark Declarative Pipelines) that loads the lakehouse.

| Part | Choice |
| --- | --- |
| UI | React, Vite, TypeScript, Tailwind + shadcn/ui, TanStack Query, React Flow, Monaco |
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

## Metadata database
Specs in Git are the source of truth; merging publishes them to the database, where the UI, MCP server and agent query them.

| Table | Holds | Written by |
| --- | --- | --- |
| `domain` | Name, owner | Seed |
| `source_system` | System, connector type | Spec publish |
| `object` | Name, tier, load mode, current spec version | Spec publish |
| `column_def` | Name, source header, type, required, pattern | Spec publish |
| `spec_version` | YAML text, Git commit, approver, time | Merge |
| `rule` | Generated and business tests | Spec publish |
| `lineage_edge` | File → staging → datalake → base, column level | Spec publish |
| `run` | `batch_id`, file, start, end, status, rows per layer | Engine |
| `recon_result` | Check, expected, actual, pass/fail | Engine |
| `test_result` | Test, run, pass/fail, sample failing rows | Engine |
| `schema_event` | Columns added, removed or retyped; decision | Connector |
| `agent_action` | Agent, tool, input summary, result, user, time | MCP server |

## React UI
| Screen | Shows | Actions |
| --- | --- | --- |
| Domain home | One card per object: tier, last run, tests passed | Open an object |
| Object page | Tabs: Spec (YAML, versions), Lineage, Runs, Tests, Data (first 50 base rows) | Run now; compare versions; accept or reject a flagged schema change |
| Onboard wizard | Upload CSV → profile (columns, nulls, candidate keys) → agent draft beside an editable copy | Draft with AI; Approve; Run |

A schema change shows as a banner on the object page with the new column, its impact and the proposed spec diff. "Ask PRISM" chat is a week-4 stretch goal.

## MCP server
| Tool | What it does | Writes |
| --- | --- | --- |
| `search_catalog` | Objects and columns by words, optionally per domain | No |
| `get_spec` | Current YAML and version | No |
| `get_lineage` | Upstream and downstream edges | No |
| `get_run_status` | Latest runs, rows per layer, reconciliation, tests | No |
| `preview_data` | Up to 50 rows from one layer | No |
| `profile_file` | Columns, inferred types, null rates, candidate keys | No |
| `draft_spec` | Drafts and validates a spec from a profiled file | Branch + PR only |
| `run_pipeline` | Runs one object end to end | Local/dev only |
| `explain_failure` | Reads a run's tests and schema events; names the likely cause | No |

Guardrails: read-only DB user for reads; writes only to a Git branch; `run_pipeline` refuses anything but local/dev; every call logged to `agent_action`; no tool returns credentials.

Register for Claude Code (writes `.mcp.json`, which is committed):
```bash
claude mcp add --transport stdio --scope project prism -- python -m prism.mcp
```

## Agents, tests and test data
- **Onboard agent:** calls `profile_file`, loads skills, calls `draft_spec`, retries until Pydantic accepts (max three tries), then shows the draft to a person.
- **Skills, chosen by rules:** `connector: file_csv` → `skills/file-csv-connector/`; `system: adyen` → `skills/adyen-settlement/`; `skills/platform-standards/` always.
- **Generated tests (code, not AI):** key unique, key not null, required not null, types parse, currency pattern, row counts per layer, SCD2 rules when used. Business tests in the spec compile to SQL the same way.
- **Synthetic data:** a seeded generator writes `settlement_detail_report_batch_<N>.csv`: mostly Settled rows, some Refunded, Chargeback and Fee rows, one balancing MerchantPayout per batch. Fixtures: a clean batch; the same batch re-sent; a batch with an extra column; a batch with a bad currency and a missing batch number.

## Four-week plan
Each week ends at a gate; week 2 starts only when the CLI run reconciles.

### Week 1: Spec and engine (gate: CLI run passes reconciliation)
- [ ] Repo, CLAUDE.md, Docker Compose working
- [ ] Spec models in Pydantic; the Adyen spec validates
- [ ] Synthetic generator and the four fixture files
- [ ] `file_csv` connector: landing columns, schema-change check
- [ ] Staging, datalake, base on Iceberg, with the MERGE into base
- [ ] Generated tests and row-count reconciliation

### Week 2: Metadata and UI (gate: UI shows lineage and runs)
- [ ] Postgres schema with Alembic; `prism publish`
- [ ] FastAPI routes: domains, objects, spec, lineage, runs, tests, data
- [ ] React domain home and object page

### Week 3: MCP and agent (gate: agent spec passes validation)
- [ ] MCP server with the nine tools; `.mcp.json` committed
- [ ] The three skills completed
- [ ] Onboard agent drafts and validates a spec from a fixture
- [ ] Every tool call logged to `agent_action`

### Week 4: Demo ready (gate: clean dry run from an empty database)
- [ ] Onboard wizard
- [ ] Schema-change banner with spec diff
- [ ] Payout-balance business test confirmed
- [ ] Scripted demo from an empty database, rehearsed twice

## Moving to another organisation's repo
1. Run `make scrub` and fix everything it reports.
2. Copy only the final code, not the history: `git archive --format=tar HEAD | tar -x -C ../prism-import`
3. In the new location: `git init`, set the work identity, one commit ("Initial import: PRISM prototype"), push.
4. Set config to the new organisation's names (landing column names, warehouse path, LLM provider) and re-run `make test`.

## Open decisions
| Item | Default |
| --- | --- |
| Where Spark runs | Docker locally; a cloud sandbox if Docker is unavailable |
| LLM access on this machine | Anthropic API key or a personal Bedrock account, via config |
| Upserts in SDP | SDP for staging and datalake; plain PySpark MERGE for base if needed |
| Postgres | Docker; SQLite through the same models if Docker is unavailable |
