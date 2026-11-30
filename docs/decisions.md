# Decisions

Newest last. Each entry: decision, why, and what would change it.

## D1. React and FastAPI for the UI
Why: Streamlit became hard to manage as the app grew. React keeps screens, state and components maintainable; FastAPI gives the UI a clean API that the MCP server can share through core.
Revisit if: the UI stays at one or two read-only screens.

## D2. One core, thin front ends
Why: the UI, Claude Code and the agent must never disagree. All logic lives in prism/core; FastAPI, the MCP server and the agent only call it.

## D3. Specs in Git, published to a database
Why: Git gives review and history; the database gives fast queries for the UI and agents. Git is the source of truth.

## D4. Spark Declarative Pipelines, with a MERGE fallback
Why: SDP is the declarative engine in Spark 4.1. If it cannot express the base upsert, base uses a plain PySpark MERGE and the spec stays the same.

## D5. SCD1 with duplicate skipping for Adyen settlement entries
Why: settlement entries do not change after a batch closes; re-delivered files must not create duplicates. SCD2 remains available per object.

## D6. Synthetic data only
Why: the prototype needs realistic shapes, not real payments. The generator follows Adyen's public report format.

## D7. Company-free code, moved as a snapshot
Why: the code will move to another organisation's repo. No company or personal references in the repo; the move copies the final code with `git archive`, not the history.

## D8. The UI edits specs through a form; YAML stays the stored format
Why: whoever onboards a source should not need to write YAML. A form with a column grid, key order and test toggles is faster and catches mistakes early. Git review, history and command-line tools still work on YAML, so YAML stays what is stored, and core generates it from the form.
Revisit if: people want to edit YAML directly in the UI often enough to justify a second editor kept in sync with the form.

## D9. Core writes YAML with a canonical writer; comments become descriptions
Why: generated YAML must be stable so diffs stay small and loading it back gives the same model. A canonical writer cannot keep free-form comments reliably, so what comments say moves into `description` fields on the spec, columns and tests.
Revisit if: a comment-preserving YAML library proves worth the extra dependency.

## D10. Pydantic in core is the only validator
Why: one set of rules for the UI, the agent and the MCP server. The form sends drafts to FastAPI and shows the returned errors by field path; TypeScript types are generated from the OpenAPI schema instead of copied into the UI.
Revisit if: round trips make the editor feel slow; then mirror only simple checks in the browser.

## D11. Spec lifecycle: draft in the database, approved in Git, published to the database
Why: drafts change on every keystroke and should not create commits. Approval is the point where a spec enters Git, which stays the source of truth for approved specs (D3). Publishing loads the approved YAML into the database. One open draft per object keeps edits from colliding.
Revisit if: several people edit the same object at once.

## D12. Two spec store modes: local Git for the demo, GitHub pull requests behind config
Why: the demo must not depend on the network or on someone merging a pull request mid-demo, so `local_git` commits to a local branch and the UI publishes it. `github_pr` keeps review in pull requests for shared use and never pushes to the default branch.
Revisit if: the target organisation reviews specs somewhere other than GitHub.

## D13. Domains and source systems are specs too
Why: if domains came from a seed script, the UI could not add one without a second source of truth. `specs/<domain>/_domain.yaml` goes through the same draft, approve and publish path as object specs.
Revisit if: domains and systems come from an existing catalogue in the target organisation.

## D14. A rule-based drafter in core comes before the agent
Why: the wizard and editor can be built and tested in week 3 without AI, the demo still works if the LLM is unavailable, and the agent starts from a sensible draft instead of a blank page.

## D15. The UI reaches the agent through a drafter interface in core; long steps are jobs
Why: FastAPI must stay thin and call only core (D2). Core defines the drafter interface; the rule-based drafter and the onboard agent are two implementations chosen by config. Profiling, AI drafting, runs and publishing can take seconds to minutes, so they run as jobs the UI polls.
Revisit if: jobs need to survive restarts or run on other machines; then use a real queue.

## D16. Edits to published specs are labelled compatible or breaking
Why: changing a key or narrowing a type affects data already in base. The editor labels the change, shows what it affects and asks for an extra confirmation when it is breaking. The prototype does not backfill.
Revisit if: breaking changes become common enough to need automatic rebuilds.

## D17. UI editor before the agent in the four-week plan
Why: onboarding sources and managing specs from the UI is the main ask. The editor and wizard move to week 3 and the agent to week 4, where it plugs into screens that already work. MCP tools are thin wrappers over core functions that exist by then. A cut order for late weeks is in docs/plan.md.
Revisit if: week 3 ends without the gate passing; then apply the cut order before moving on.

## D18. Null-safe business key for settlement entries
Key: `merchant_account, batch_number, journal_type, psp_reference, modification_reference`. Fee and MerchantPayout rows have no PSP reference, so blank key parts hash as empty strings (`key_hash` in base), and base MERGEs on that hash. `key_not_null` checks the key columns marked `required` (merchant account, batch number, journal type); optional key parts may be blank. A spec must mark at least one key column `required`. Fee rows carry their own modification reference, which keeps them unique.
Why: a key that drops the PSP reference cannot tell settled payments apart, and a plain not-null test on every key column would fail every Fee and payout row.
Revisit if: a realistic sample shows two entries with the same key, or fee rows without a modification reference.

## D19. Week 1 runs on a local Iceberg engine (PyIceberg) behind an engine interface
The first engine is `prism/engine/local_iceberg.py`: PyIceberg with a SQLite catalog and a local warehouse folder. Staging is overwritten per batch, datalake is append-only and partitioned by `load_date`, base gets an SCD1 MERGE (insert new keys, update changed rows, skip exact duplicates, keep `created_ts`). Tables carry the merge-on-read properties; PyIceberg itself writes copy-on-write, Spark honours the properties.
Why: the demo has to run on a Windows laptop quickly. PySpark on Windows needs Java plus Hadoop's winutils for local writes, and Iceberg needs its runtime jar; PyIceberg needs none of these and writes real Iceberg tables. Core talks to an `Engine` interface, so the Spark Declarative Pipelines engine plugs in next without changing the spec, the tests or the CLI.
Revisit: add the Spark/SDP engine (Docker or a cloud sandbox) before relying on volume or merge-on-read behaviour; this departs from the CLAUDE.md engine rule until then.

## D20. Week 1 run records live in a local ledger
Loaded file hashes, runs (rows per layer, test and reconciliation results) and schema events are written as JSON under `warehouse/_prism/`. A file whose content was already loaded is skipped unless `--force` is given.
Why: the metadata database arrives in week 2; the ledger records keep the same fields as the planned `run`, `recon_result`, `test_result` and `schema_event` tables so they move over directly.

## D21. Staging failures stop the load; to-confirm business tests only warn
A schema change stops the load before staging (`stop_and_flag`). Failed generated tests at staging stop the load before datalake. Business tests with `status: to_confirm` (the payout-balance rule) report `warn` instead of failing the run. Timestamps convert to UTC using the column named in `time_zone_from`.
Why: bad rows should never reach the lake, and a rule nobody has confirmed should not block loads.

## D22. First UI slice: one local server, few web dependencies
`python -m prism serve` starts FastAPI on 127.0.0.1:8000 and serves the built React app from `web/dist` on the same port, so the demo is one command after a build. The UI uses hash routes so FastAPI needs no routing rules. Dependencies added: Python `fastapi`, `uvicorn` (and `httpx` for tests); web `react`, `react-dom`, `vite`, `@vitejs/plugin-react`, `typescript`, and for tests `vitest`, `jsdom`, `@testing-library/react`, `@testing-library/dom`. Tailwind, shadcn/ui, TanStack Query, React Flow and Monaco are not added yet: plain CSS, a small fetch hook and a `<pre>` YAML view cover the slice.
Why: the person needed a visual demo quickly on a Windows laptop with no Docker; every library left out is one less thing to install and approve.
Revisit when: the form editor grows (week 3); add the planned libraries then, with approval.

## D23. Until the metadata database exists, the UI reads files and the ledger through core
`prism/core/catalog.py` lists domains and objects from `specs/`, runs, test results and schema events from the ledger (D20), and table previews from the engine. FastAPI only calls it. Run now runs synchronously behind a lock (no job runner yet); it can land one of the four synthetic samples first, so the demo can be clicked through. `POST /api/local/reset` deletes `landing/` and `warehouse/` only when both sit inside the repo folder.
Why: the UI should not wait for week 2; the catalog functions keep the same shape when they move onto the database.
Revisit: week 2 swaps the ledger for the database tables and Run now for a job.

## D24. Spec editor preview before the spec lifecycle
Edit spec opens a form (basics, source, column grid, key order, base, tests). Every change is sent to `POST /api/spec/preview`; core validates it with the Pydantic models and returns the canonical YAML, errors with field paths, and a change label against the published spec (`classify_change`, a first cut of D16). Nothing is saved: Save draft, Approve and Publish stay disabled until the draft, approve and publish lifecycle exists. A flagged schema change opens the editor with the new columns added as optional strings, named by a rule (snake_case of the header).
Why: it shows the form-to-YAML flow and core-only validation (D10) now, without inventing storage that week 2 replaces.

## D25. API types are hand-written for now
`web/src/api.ts` declares the response types by hand. D10 says they come from the OpenAPI schema through `openapi-typescript`, which still needs approval as a dependency.
Revisit: generate them once `openapi-typescript` is approved.

## D26. Enterprise look: Tailwind, shadcn/ui, TanStack Query and Table
The person approved the plan's UI libraries and asked for an enterprise look. Added: `tailwindcss` with `@tailwindcss/vite` (v4), shadcn/ui components copied into `web/src/components/ui` (with `class-variance-authority`, `clsx`, `tailwind-merge` and the Radix primitives `react-slot`, `react-tabs`, `react-select`, `react-dropdown-menu`), `lucide-react` icons, `@tanstack/react-query` for server state, `@tanstack/react-table` for the data preview, and `@types/node` for the Vite config. The app has a sidebar shell, breadcrumbs, light, dark and system themes, KPI cards and status badges. React Hook Form, React Flow, Monaco and openapi-typescript come with the week 3 editor and lineage work.
Why: a consistent design system makes the demo read as a product, and these are the libraries the plan already chose. The Tailwind and Rollup native binaries for Windows are in `package-lock.json`, so `npm ci` works there.
Also: engine sessions, runs and resets now take turns behind one lock, because parallel UI requests on a fresh warehouse raced to create the SQLite catalog.

## D27. Spec lifecycle with a local store for the demo
Save, approve, publish and discard work from the spec editor. Drafts are JSON files under `warehouse/_prism/drafts/`; a published version is written to `warehouse/_prism/published/<domain>/<object>/v<N>.yaml` (plus who approved it and the change label) and becomes the live spec. The repo's `specs/` file stays the baseline (version 1). One open draft per object; editing an approved draft sends it back to draft; an unchanged draft cannot be approved; a breaking change needs a confirmation tick; publishing a draft started from a schema change marks that event accepted. The approver name comes from `PRISM_APPROVER` (default "local user"). Iceberg tables gain new spec columns by schema evolution (`union_by_name`), so a re-run after publishing loads the file that was flagged.
Why: the person needs an end-to-end demo within a day on a Windows laptop. Writing into `specs/` or committing to the person's working branch (`local_git`, D12) would change their checkout during rehearsals; the local store needs no Git or database, and "Reset local data" returns to the committed baseline.
Revisit: week 2 moves drafts and versions into the metadata database and adds `local_git` and `github_pr` approval as the plan describes.

## D28. Onboarding wizard without AI
Onboard a source object: pick the source system, upload a CSV (or use the synthetic payout sample from `data/synthetic/payouts.py`), see the profile, name the object, and generate a draft spec that opens in the spec editor; approve and publish make it version 1, and Run now lands the uploaded sample. Core profiles with the same parser staging uses (types, blanks, distinct counts, examples, a currency pattern) and picks the smallest set of filled, unique columns as the key. Uploads are CSV only, UTF-8, at most 20 MB, stored under `warehouse/_prism/samples/` and sent as the raw request body, so no multipart dependency is needed. Run now offers only the samples whose file names match the object's file pattern.
Why: it completes the plan's demo story (onboard, review, publish, run) without the agent; the agent can later replace the rule-based drafter behind the same draft.
Revisit: the size limit and how long samples are kept (open question); profile on more rows than the first 5,000 when files grow.
Two-file demo: `data/demo/payouts_v1.csv` and `payouts_v2_new_column.csv` are committed synthetic files (a test checks they match `data/synthetic/payouts.py`), and the object page has "Upload file and run" so a new delivery can be uploaded and run in one step.

## D29. AI spec drafting in the onboarding wizard, with the rule-based draft as the fallback
"Draft with AI" in the wizard sends the column profile, the first 15 sample rows and the rule-based draft to the configured model (`prism/core/llm.py`, one Messages API call) and asks for a JSON spec plus a short rationale. `prism/core/ai_draft.py` pins what the person already chose (domain, object, owner, source system, connector, location, file pattern), checks that every file header is kept exactly once, validates with the Pydantic spec models, and checks the draft against the whole profiled sample (types parse, required columns have no blanks, patterns match, the key is unique). On a problem it asks again with the errors, at most three tries (as the plan's onboard agent does). If the SDK is missing, no key is set, the call fails or no try validates, the draft is the rule-based one and the editor shows a notice saying why; the wizard shows up front whether AI is set up. AI business tests are saved as `to_confirm`, and tests the engine does not implement yet are skipped without blocking.
Provider and model come from `llm` in `config.yaml`: `anthropic` (key from the env var named by `api_key_env`, default `ANTHROPIC_API_KEY`) or `bedrock` (`region`, and the AWS profile from the env var named by `aws_profile_env`). Defaults: `claude-opus-5-5`, or `anthropic.claude-opus-5-5` on Bedrock, effort `low` so the wizard answers within about a minute. `PRISM_LLM_PROVIDER`, `PRISM_LLM_MODEL` and `PRISM_LLM_REGION` override config. Core reads `.env` itself (a few lines, no dependency) and never overrides a variable that is already set.
Bedrock with AWS SSO (the organisation has no Anthropic API key): the client signs requests with the AWS profile named in `PRISM_AWS_PROFILE` through boto3, so an SSO profile from `aws configure sso` works after `aws sso login`, with no API key. The region comes from `llm.region` or, when unset, from the profile. `llm.bedrock_api` picks the Bedrock Messages API endpoint (`mantle`, default) or bedrock-runtime InvokeModel (`invoke`) for accounts where only that is enabled. An expired or missing SSO session shows "Run: aws sso login --profile <name>" in the fallback notice; the status check makes no network call.
Dependency: the official Anthropic Python SDK as optional extras, approved by the person: `pip install -e ".[ai]"` (Anthropic API) or `".[ai-bedrock]"` (Bedrock). The base install does not need it.
Why: the demo is due within a day, so a single validated call in core is the shortest safe path; the person reviews every draft in the editor, and nothing the model returns is published without Approve and Publish. Strands, the MCP server and the agent loop are not needed for this step.
Not done: AI naming of new columns in a schema-change draft (they still arrive as optional strings named by rule); the `agent_action` log; a job with progress instead of a synchronous request.
Revisit: move the drafter behind the MCP server and the onboard agent in week 4, keeping this validation and fallback.

## D30. Business tests are row conditions the engine runs on every load
A business test's `rule` is a condition every row must meet, written over the spec's column names, for example `net_amount = gross_amount - fees` or `status IN ('Paid', 'Failed')`. `prism/core/rules.py` parses a small SQL-style language (comparisons, arithmetic, AND/OR/NOT, IS NULL, IN, BETWEEN, LIKE, and ABS, ROUND, COALESCE, UPPER, LOWER, LENGTH, TRIM) and evaluates it on the typed rows in Python: nothing goes to eval or a database, and no dependency is added. The rules run in staging on the batch being loaded, and the results appear in the Tests tab with sample failing rows. An `active` rule that fails stops the load before the datalake, and a `to_confirm` rule only warns. As in a SQL CHECK constraint, a NULL result passes. Spec validation rejects a rule the engine cannot parse, so the editor flags it before approval. Business tests implemented in code (`batch_balances_to_payout`) keep their words and still run on base. The AI drafter is told the language and must propose rules that every sample row meets.
Why: the person saw AI-generated rules reported as "not implemented yet; skipped". The demo is due within a day, and the planned DuckDB and sqlglot route needs a dependency approval. This covers single-row rules without either.
Revisit: rules across rows or objects (aggregates, joins with other catalog objects) need a SQL engine. Use DuckDB or Spark SQL when the base and master screens arrive, and keep this language as the subset that runs anywhere.

## D40. LLM settings from the UI, layered over config, Bedrock with SSO first
Settings > LLM connection (`#/settings/llm`) sets provider, model id, effort, timeout, region, AWS profile and the Bedrock endpoint. Values are read on every call, lowest to highest precedence: built-in default, `config.yaml` (or `config.example.yaml`), `settings.local.yaml`, environment variables (`PRISM_LLM_PROVIDER`, `PRISM_LLM_MODEL`, `PRISM_LLM_REGION`, the env var named by `aws_profile_env`). The page shows each value's source; a field set by an environment variable is read-only there. `settings.local.yaml` sits at the repo root, is gitignored, is written only by the page (`prism/core/settings_store.py`), and `make scrub` fails if it is tracked. `config.yaml` is never rewritten, so its comments survive. `settings.ui_editable: false` makes the page read-only, and writes are refused unless the request comes from this machine.
Bedrock: the page lists profiles from the AWS config and credentials files with the standard library (`configparser`, no new dependency), marks SSO profiles, masks account ids, and reads only `expiresAt` from the SSO token cache to show "Signed in, expires in ...", "expired" or "not signed in". "Sign in with SSO" runs `aws sso login --profile <name>` as a background job and shows the device code; without the AWS CLI it shows the command and the install link. Creating SSO profiles from the page is left out: `aws configure sso` does it, and editing the person's AWS config from a web page is a step to agree first. PRISM stores only the profile name.
Anthropic: the API key is write-only. It is written to `.env` under `api_key_env` (other lines kept) and set in the running process; responses carry only whether it is set and its last four characters.
Test connection: SDK installed, credentials found (key, or profile, SSO session and resolved role credentials), then one small Messages call. It can test unsaved form values. The last result of the saved settings is kept in `settings.local.yaml` and drives the top bar pill ("AI: connected", "not set up", "sign in to AWS", "last test failed", "not tested"); saving settings or the key clears it.
Why: the organisation laptop reaches Claude only through Bedrock with SSO, and the person asked for a page instead of editing files. A local file plus `.env` needs no new dependency; an OS keychain would need `keyring`.

## D41. Connector types: file_csv, jdbc and cdc
A source system's `connector` is `file_csv`, `jdbc` or `cdc`. `file_csv` and `cdc` systems need a `landing_location`; a `jdbc` system needs a `connection_ref`, the name of an env var or secret (UPPER_SNAKE_CASE), never a connection URL. The object spec's `source` block is a Pydantic union chosen by `connector`: `file_csv` keeps `location` and `file_pattern`; `jdbc` has `source_schema`, `source_table`, `extract` (`full` or `incremental`, which needs a `watermark_column`); `cdc` has `location`, `file_pattern`, `op_column`, `op_values` (insert, update, delete codes) and `sequence_column`. Referenced columns must exist. Objects gain optional `group` (for example the source schema) and `tags`. Existing specs validate unchanged.
Only `file_csv` objects run: reading from a database and applying CDC deletes is engine work outside the prototype's scope, so Run now, run options and the CLI refuse `jdbc` and `cdc` objects with "not available yet", and the onboarding wizard offers only `file_csv` systems.
Why: the organisation's finance domain mixes file deliveries, a database extract and a CDC feed; the specs and navigation should show that shape now, and the engine can follow.

## D42. Navigation by domain, source system, object
The sidebar has a domain switcher, the domain's source systems (connector icon, object count, health dot) and up to five recent objects kept in the browser; it never lists every object. Health is per object, worst first: failed (last run failed), schema change (waiting decision), draft (open draft), healthy, never run; a system shows its worst object. Routes: `#/domains/:domain`, `#/domains/:domain/sources/:system[/runs|/drafts]` with filters in the query string, and the unchanged object routes, whose breadcrumb is domain / source system / object / tab. The domain page has KPIs, a source systems table and a "Needs attention" list (failed runs, failed tests, waiting schema changes, drafts to review, including new objects). The source system page has a filterable, sortable, paged objects table (TanStack Table, already in the app). Search (`GET /api/search`, `prism/core/navigation.py`) ranks exact, prefix, contains and description matches across domains, systems, objects and columns, for the Ctrl+K palette and the domain page; the MCP server can reuse it. The palette is hand-built, so `cmdk` was not added.
Specs load from `specs/<domain>/<object>.yaml` and `specs/<domain>/<system>/<object>.yaml`; object names stay unique per domain (a duplicate is an error), so routes and table names do not change.
Summaries read the ledger and drafts once per page and count base rows only for objects that have run, because counting creates empty Iceberg tables.
Not done yet: bulk actions on the objects table, the Settings tab of a source system, and bulk onboarding.

## D43. Synthetic example source systems
`data/synthetic/catalog_seed.py` generates the specs of three example systems with generic names: `jdbc_extract_system` (25 tables in schemas gl, ap, ar and ref), `eft_files` (8 full-load files) and `cdc_feed` (1 change feed). They are committed under `specs/finance_accounting/<system>/`, generated, never hand-edited; a test checks they match the generator. They have no data and never run.
Why: the grouping, filters and search only make sense with more than one system and more than a handful of objects; real system names stay out of the repo.

## D44. Reprocess a file that is already loaded
A file whose content hash is in the loaded-files record is still skipped by default, so a re-sent file never loads twice. The record now keeps the spec version the file was loaded with, and the skip message says when the live spec is newer ("loaded with spec version 1; the live spec is version 2") and that Reprocess runs it again. Reprocess is the existing `force` flag, now in the UI: a Reprocess button on a run result with skipped files, and "Reprocess the selected file" in the object page's menu. The CLI keeps `run --force`. A reprocess is a new batch: staging tests and business rules run with the live spec, the datalake gets a new append-only batch, and the base MERGE updates changed rows and skips exact duplicates, so base row counts do not double. The run records `reprocessed_from` (the earlier batch) and `spec_version`.
Not automatic: reprocessing every landed file whenever the spec version changes would also rerun older files that lack a column added later, and flag them as schema changes. A person chooses which file to reprocess.
Why: after editing a spec or its tests, the person needs to see the new tests run on the file they already have.

## D45. Rename an object
`domain` and `object` cannot change inside a draft: saving a draft with another name is refused with "use Rename object". Renaming is a separate action (`POST /api/objects/{domain}/{object}/rename`, the editor's "Rename…" next to the object name, and the object page's menu). It is allowed for objects onboarded from the UI. It moves the published versions (rewriting `object` in each and recording the rename in the latest version's metadata), the drafts, the staging, datalake and base tables (Iceberg catalog rename; data files stay where they are), and the runs, schema events and loaded-file records. An onboarded object that was never published has only its draft, which is moved. The new name must be snake_case and unused; old links stop working. Batch ids keep the old table name, since they are historical.
Objects defined by a file in the repo's `specs/` folder cannot be renamed from the UI: the file is the source of truth, so the rename is a pull request that renames the file and its `object` together. The page says so.
Why: the object name is its identity: it names the spec folder, the tables and the run history. Letting it change in a draft would publish a second object and orphan the first.

## D46. Domain onboarding from the UI, saved in the local store
"New domain" creates a domain spec (name, owner, description, and the new optional `steward`, `classification` (public, internal, confidential, restricted) and `tags`) with its source systems. Blank landing folders default to `landing/<domain>/<system>/` and blank JDBC connection secrets to `PRISM_<SYSTEM>_URL`. It is validated by `DomainSpec`, previewed as YAML, and written to `warehouse/_prism/domains/<domain>.yaml` (`prism/core/domain_store.py`, `prism/core/domains.py`). Repo domains (`specs/<domain>/_domain.yaml`) win on a name clash, stay read-only in the UI and change by pull request. Only a UI-created domain with no objects or open drafts can be deleted. "Reset local data" removes UI domains like every other local change. The home page (`GET /api/portfolio`) shows one card per domain instead of opening the first one.
Why: the demo needs to show a new domain end to end without editing files, and the local store keeps the repo specs as the reviewed source of truth.

## D47. Demo sign-in, not an identity provider
A sign-in page gates the UI. Users and roles (admin, engineer, steward, viewer) come from `auth.users` in config; all share one demo password from `PRISM_DEMO_PASSWORD` ("prism" when unset, and then shown as a hint). The session is an HttpOnly cookie signed with HMAC-SHA256 (`PRISM_SESSION_SECRET`, or a random key per process). The API stays open by default so the CLI, tests and other front ends are unaffected; `auth.enforce_api: true` makes it refuse requests without a session. The signed-in name becomes the draft author (replacing `PRISM_APPROVER`, which remains the fallback). Roles are shown but not enforced yet. SSO is shown as "not configured". No new dependencies.
Why: an enterprise-style demo needs a sign-in and named actors; a real deployment puts the organisation's SSO (OIDC) in front of the app instead.

## D48. Activity log
`GET /api/activity` (`prism/core/activity.py`) merges sign-ins, sign-outs and domain changes (appended to `warehouse/_prism/activity.jsonl`) with pipeline runs from the ledger and drafts from the draft store, newest first, filterable by kind. Runs and drafts are read in place, not copied.

## D49. Database sources: a DB-API connector, a sample SQLite database, table import and runnable jdbc objects
The `jdbc` connector (`prism/connectors/jdbc/`) speaks Python DB-API through a small driver registry keyed by URL scheme. `sqlite` uses the standard library and backs the local demo; `odbc` uses pyodbc when it is installed (optional, not a dependency) and ODBC catalog calls, so it is not tied to one vendor; `register_driver()` lets another organisation plug in its own driver, for example a JDBC bridge. A leading `jdbc:` in a URL is ignored. SQLite has no schemas, so sibling files `<stem>.<schema>.db` are attached as schemas.
Connections: specs and `_domain.yaml` keep only `connection_ref`. The URL comes from the environment or `.env`; the UI writes it to `.env`, write-only, and shows only a label without secrets (driver and file, DSN or server). Writes are refused unless the request comes from this machine. A jdbc source system can be added from the UI; it is stored under `warehouse/_prism/systems/<domain>.yaml` and appended to the domain when it loads, and resetting local data removes it.
Import: list tables (row counts, primary keys, and whether each is already in PRISM or has an open draft), select, and import. Each table becomes a rule-based draft from its metadata: snake_case names, types from declared column types (profiled on a sample when a column has no declared type), required from NOT NULL, key from the primary key (suggested from a sample when there is none), and `extract: incremental` with a watermark when a timestamp column is named like updated or modified, otherwise `full`. "Import as drafts" leaves review to the spec editor; "Import, publish and run" approves, publishes and loads in one click, which the person chooses explicitly.
Run: a jdbc run extracts the table to a CSV snapshot in landing (`landing/<domain>/<system>/<schema>/<table>/load_date=.../`), with every table column in the header, then runs the normal pipeline. So a column added in the database stops the load and is flagged like a file change, and an unchanged full snapshot is skipped as already loaded. Incremental runs read rows past the last watermark, kept in `warehouse/_prism/jdbc_watermarks.json` and moved only after a successful load; a run with no changed rows is recorded as skipped. "Full re-extract" ignores the watermark, and so does Reprocess (D44) on a jdbc object, so it reads the whole table again and the base MERGE skips unchanged rows. This replaces the "not available yet" rule of D41 for jdbc; cdc still does not run.
Sample database: `data/synthetic/sample_db.py` builds seeded SQLite files under `data/synthetic/out/sample_db/` (gitignored) whose gl, ap, ar and ref tables match the D43 specs column for column, plus a treasury schema with three tables that are not in PRISM, to try import. "Simulate source changes" updates and adds rows so the incremental path can be shown.
Why: the person needs a database source in the demo on a Windows laptop with no admin rights and no database server. SQLite and the standard library need nothing installed; SQLAlchemy and JDBC (a JVM) were not added.

## D50. Base and master are model specs, designed on their own page
Onboarding ends at the datalake. Base and master tables are model specs (`prism/core/model_spec.py`): inputs (catalog objects or other models, each with an alias that is its SQL table name), a build that is either a mapping (primary input, joins with key pairs, filters, target columns as SQL expressions) or one SQL SELECT, a key, `scd1` history, generated tests and business rules as SQL conditions, and an optional `agent` note. Examples live in `specs/<domain>/models/` (the object loader skips that folder); the UI saves drafts and published versions to `warehouse/_prism/models/` like D27. The Models page (`#/models/:domain`, sidebar "Models: base and master") lists them; the designer has Target, Inputs (catalog checkout), Build (Visual, SQL, Ask the agent), Key, tests and preview, and Runs. A mapping converts to SQL one way. `layer: master` and model-on-model inputs are allowed.
Why: one base table often joins several files or tables, from any source system; the person asked for a separate page that imports multiple objects and can work through the UI or an agent.
Revisit: master is a scope change in CLAUDE.md; SCD2, mart, and runs triggered by input loads are not built.

## D51. Models run locally on DuckDB over the objects' data
`prism/core/modelling.py` runs a model's SQL in an in-memory DuckDB connection over Arrow tables. An object input is its datalake data, latest row per key; an object with no data (all `jdbc` and `cdc` objects today) uses a seeded synthetic sample made from its spec (`prism/core/sample_data.py`), with id columns in one shared range so joins match, and the page labels which inputs are synthetic. The SQL must be one SELECT (DuckDB's parser decides), and file and network access is switched off and locked before it runs. Preview writes nothing and reports row counts, unmatched rows and fan-out per join, key duplicates, and business rules with failing samples (NULL passes, as in D30). Run locally rebuilds the Iceberg table `<layer>.<model>` in full, keeps `created_ts` per key, and stops before writing when an active test fails. DuckDB was approved by the person; `sqlglot` is not needed yet.
Why: real SQL with no server; the same plain SQL can run on Spark later, where incremental MERGE replaces the full rebuild.

## D52. Agent skills for modelling are markdown files
A skill is a markdown file in `prism/core/model_skills/` (front matter: name, title, layers, description; body: instructions). Four ship: conform and join, latest record per key, reconcile two sources, master golden record. The agent gets the skill, the person's prompt, and the inputs' columns, keys, descriptions and five synthetic rows; it replies with requirements, SQL, key, description, rules and rationale. Core previews the SQL and sends errors back (at most three tries); rules arrive as `to_confirm`. Without an LLM connection the page shows the rule-based suggestion (join on matching key or id columns, then key stems such as `gross_currency` to `currency_code`) with a notice.
Why: the person wanted a skill picker and a prompt box; files keep skills reviewable and easy to add.

## D53. Onboarding starts with the source type
The onboarding wizard's first step asks how the data arrives: File based (CSV today), JDBC, CDC (Qlik), CDC (AWS DMS), Kafka, or Salesforce with a choice of Bulk API, AppFlow or Pub/Sub API. The list comes from core (`GET /api/source-types`, `prism/core/source_types.py`) so the front ends do not hard-code it. File based goes to the sample-upload flow and JDBC to the source system's "Connection and tables" tab (D49); both run. The others open a connection-details form: pick or create a source system of that type, name the object, give the type's fields and the column names (or profile a sample file), and core drafts the spec, which is reviewed, approved and published like any other. Run says "not available yet" for them.
Spec model: `connector` gains `kafka` (topic, message format, start offset) and `salesforce` (api `bulk_api`, `appflow` or `pubsub_api`, sobject, full or incremental with a watermark, AppFlow flow name, Pub/Sub channel). CDC stays one connector; the tool is a property of the source system (`cdc_tool: qlik | aws_dms`), since one tool writes every change file of a system. Drafting a CDC object adds the tool's operation and sequence columns (`header__change_oper` and `header__change_seq` for Qlik, `Op` and `transact_seq` for DMS); an incremental Salesforce extract adds `SystemModstamp`. Kafka and Salesforce systems, like jdbc, name a connection secret in `connection_ref`, never a URL or password. Existing specs load unchanged; the repo's `cdc_feed` system is marked `cdc_tool: qlik`. The New domain wizard offers the same six types.
Why: the person onboards from many kinds of source (file feeds, a JDBC extract, Qlik and DMS change data, Kafka, Salesforce), and the first question should be which kind, so each gets the right form even before its engine exists.

## D54. The model designer is a five-step wizard; model specs carry their target columns
The Models page was one crowded screen. The designer is now a wizard: Target, Inputs, Build (Visual, SQL, Ask the agent), Verify (key, business rules, row counts, join warnings and test results on one step, with the output data and the SQL in a popup), and Review and publish (target columns, Save draft, Publish, Run locally, runs and the built table in a popup). A new model starts at Target; an existing one opens on its review and any step can be reopened from the stepper.
Model specs gain `columns` (name, type, description), filled by core from the build on every save and publish, with descriptions from the mapping or the input column of the same name. Publishing refuses a model that does not build, so a published model always lists its target columns; repo examples without them show columns worked out from the build. SQL models previously listed no target columns anywhere, which is the bug the person saw.
Model SQL is formatted with `sqlglot` (pure Python, new dependency) for display, after "Edit as SQL", for the agent's SQL and with a "Format SQL" button; SQL that does not parse is shown as written.

## D55. Database types and sign-in when adding a database source
Add database source asks for the database type, then host, port, database (service name for Oracle, file path for SQLite) and the sign-in method that type supports: SQL Server login, Windows (integrated), Microsoft Entra ID password or integrated (SQL Server, through pyodbc and Microsoft's ODBC driver); user and password or wallet (Oracle, python-oracledb thin mode, no Oracle client); user and password or Kerberos (PostgreSQL, psycopg); user and password (MySQL, pymysql); TD2, LDAP or Kerberos (Teradata, teradatasql); none (SQLite). The sample database stays the first choice. A raw URL can still be typed for ODBC DSNs and plugged-in drivers.
The form fields become one URL kept in `.env` under the system's `connection_ref`, as in D49; integrated and Kerberos sign-ins store no password. The saved fields (never the password) refill the form, and a blank password keeps the saved one while the type, host and user stay the same. The form shows the Python library each type needs, whether it is installed, and the pip command; the libraries are not added to pyproject, so nothing new installs unless the person chooses a type. Vendor drivers read metadata from catalog views (information_schema, ALL_TAB_COLUMNS, DBC.ColumnsV, ODBC catalog calls). They are tested with fake DB-API modules for connection arguments, not against live servers.
Why: the organisation reads SQL Server, Oracle and Teradata with Windows, LDAP or Kerberos sign-in, and a single URL box hid both the choice and what to install.

## D56. The datalake keeps SCD2 history by standard; base supports SCD2
Object specs gain `datalake.history`, `scd2` by default (`append` stays available per object). The datalake table adds `key_hash`, `effective_from`, `effective_to` and `is_current`, keeps its load-date partition, and merges each batch on the null-safe key: a new key or a changed record hash becomes a new current version and closes the one it replaces, a row equal to the current version is skipped (so reprocessing adds nothing), and a delete (`op_type` D) closes the current version and is kept as a closed version itself. An append-only table is converted in place on its next load (repeats of the same record hash dropped, each version valid until the next one loaded). Reconciliation reads staging = datalake new + changed + unchanged. Models read the current versions only. Base `history: scd2` now works in the local engine with the same columns; an engine error becomes a failed run with its message instead of an HTTP 500.
Why: the platform standard is SCD2 in the datalake, and a scd2 base spec crashed Run now.

## D57. A source system is the business system; the ingestion method is separate
The seeded systems were named after their method and are renamed: `jdbc_extract_system` to `erp_core` (connection `PRISM_ERP_CORE_URL`), `eft_files` to `bank_gateway`, `cdc_feed` to `finance_ledger`. The method stays the system's `connector` (and `cdc_tool`) and shows beside the name. New domain, onboarding and Add database source label the fields "source system name" and "ingestion method", and refuse a name made only of method words (jdbc, cdc, files, extract, feed, system, and so on). Because table names contain the system name, a local warehouse built before the rename is moved once at startup (`prism/core/system_renames.py`): tables, run history and loaded-file ledger, JDBC watermarks, specs published or drafted from the UI, landing folders and the `.env` connection.
Why: in the organisation a source system (an ERP, a payments platform) can be read by JDBC, files or CDC; grouping by method hid which business system the data comes from.

## D58. SCD2 columns follow the organisation's standard, from config; every row carries etl_business_date
SCD2 columns are `record_effective_date`, `record_expiration_date` and `latest_row_indicator` (`Y`/`N`), set under `scd2:` in `config.yaml` like the landing columns. A current version's `record_expiration_date` is the open-end date `9999-12-31` (configurable, or null). A table written with the earlier names (`effective_from`, `effective_to`, `is_current` true/false) is rewritten once with the new names when the engine next opens it. Every run has a business date (`etl_business_date`, a landing column): Run now and the API take it, it defaults to today in UTC, it is written on every staging, datalake and base row and recorded on the run.
Why: the organisation's SCD2 standard uses these names, and loads need the business day they belong to, separate from the load time, for SCD2 and backfills.

## D59. The datalake's effective date can come from arrival, the business date, a column or the file name
`datalake.effective_date` is left out (arrival time), `business_date`, `column` (with `effective_date_column`, a date or timestamp column) or `file_name` (with `effective_date_pattern`, a regular expression whose first group is the date, and `effective_date_format`, `%Y%m%d` by default). The spec editor shows the choice.
Why: when a version becomes valid depends on the source: CDC carries a change time, daily extracts belong to a business date, some files name their date.

## D60. APS replaces the generic JDBC seed; full snapshots close missing keys
The seeded JDBC system is `aps` (connection `PRISM_APS_URL`) with `onetimetransaction` and `paninfo`, both full extracts every day (`load_mode: full_file`, effective date = business date). The sample database holds schema `aps` with those two tables plus `recurringtransaction`, `chargeback` and `merchantinfo` for the import demo; "Simulate source changes" now also removes one row per table. The 25 generic `erp_core` tables, the treasury schema and the `gl_journal_entry` model are removed; `card_transaction` (APS transactions with card details) replaces that model and `settlement_entry` joins the APS transactions instead of the currency table. In an SCD2 datalake, a full-file object closes the current version of every key missing from the snapshot (`datalake_deleted` on the run).
Why: the demo should show the person's real source shapes; a full extract that never closes removed keys keeps deleted rows current forever.

## D61. Qlik CDC files run: changes apply in sequence order, before-images skipped
CDC objects run like files. The connector maps the operation column through `op_values` (with `before_image`) onto `op_type`, and leaves the tool's header columns (`source.header_prefix`, plus the op, sequence and timestamp columns) out of the record hash. The datalake applies changes per key in `sequence_column` order: each insert or update becomes a version, a delete closes the key and keeps the tombstone, before-images and changes at or below the current version's sequence are skipped (so reprocessing adds nothing). Base takes the last change per key and removes deleted keys; superseded changes count as skipped so reconciliation holds. The seeded `fin` system (Qlik) has `payment_in_transit` with two synthetic Qlik change files (`python -m data.synthetic.qlik_cdc`). Qlik drafts from the onboarding wizard get `before_image: B` and `header_prefix: header__`.
Why: CDC (Qlik) is one of the organisation's main ingestion methods; header columns and order come from the Qlik Replicate documentation.

## D62. The object page shows staging and datalake, not base
The Data tab offers Staging and Datalake and opens on Datalake. Base and master tables are built and shown on the Models page (D50).
Why: onboarding an object covers the datalake; base belongs to models.

## D63. Production runner: our own load patterns; run control, audit, controls and notifications designed
`docs/run-control-and-controls.md` confirms one metadata-driven Spark runner with load patterns on Iceberg MERGE (D47) over Spark 4.1 Declarative Pipelines, and designs: the run control, load state (watermarks, Iceberg snapshot ids), table audit and control result tables; objects identified by `domain.system.object` plus a generated, never reused `object_id`; staging read incrementally by snapshot id as the standard hop to the datalake; datalake load assurance, base reconciliation and integrity, and custom SQL controls on models with `fail`/`warn` severity; notifications in the spec through named channels mapped in config. Proposal only; nothing of it runs yet.
Why: the person asked how runs, CDC, controls and notifications work on Spark before building the runner.

## D64. Spark engine: one generic PySpark runner path with Iceberg MERGE, chosen per run
`prism/engine/spark_iceberg.py` implements the same `Engine` protocol as the PyIceberg engine, so `run_file`, the checks, the ledger and the specs are unchanged. Staging is append-only (one Iceberg snapshot per batch); the datalake reads staging incrementally by snapshot id from `load_state.last_snapshot_id`, one snapshot per `MERGE INTO` (SCD2 with the configured column names, Qlik CDC apply, full snapshots closing missing keys), and advances the state only after the MERGE commits; a batch that stops at staging is recorded in `staging_rejected` and never read. Base reads this run's batch from staging by batch id and MERGEs it (SCD1 or SCD2). After each layer the engine runs controls: one latest row per key (fail: stops the run before base), no overlapping windows (warn), latest datalake rows = base rows (warn). Every run, on either engine, writes the run control tables of D63 (`object_registry`, `run_control`, `load_state`, `table_audit`, `control_result`) to `warehouse/_prism/run_control.db` (SQLite, standard library; the metadata database in AWS). Locally Spark runs in-process (`local[*]`, PySpark 4.1, Iceberg 1.11 runtime) with a Hadoop catalog in `warehouse/spark`; Glue or EMR change only the session settings (`spark:` in config). The local engine stays the default; Spark is picked per run (Run now "Engine", `--engine spark`) and is offered only when PySpark, Java 17+ and, on Windows, winutils are found; otherwise Run now says what is missing and nothing is landed. Each engine has its own tables and its own record of loaded files. Tests run both engines on the same files with the same load time and require identical datalake and base tables; they skip without Spark. PySpark is an optional extra (`.[spark]`). No-admin Windows set-up: `docs/spark-local-setup.md`, `scripts/spark-env.ps1`.
Why: the demo needs the production engine running end to end, without risking the local demo; the same specs giving identical tables on both engines is the acceptance test of phase 2 of the production path (D47). Landing to staging still types rows in Python; reading landing files with Spark comes with the AWS runner.

## D65. Run log: live progress for every run, Spark stages and Spark log lines included; Windows file URIs
Every Run now collects progress lines (`prism/core/run_log.py`): pipeline steps from `run_file`, engine steps (staging snapshot, incremental read, MERGE counts, load state), controls and the result. The UI passes a log id and polls `/api/run-logs/{id}` every second; a Spark run opens the log by itself, a local run offers "Show live log". The Spark engine adds each Spark stage as it starts and finishes (status tracker) and the new lines of `warehouse/_prism/logs/spark.log`, which a generated log4j2 file fills with Spark warnings and Iceberg commits. Each file's lines are saved to `warehouse/_prism/logs/<batch_id>.log`, so the Runs tab has a Log button. Spark tables written on Windows carry `file:/C:/...` locations; PyIceberg reads them through `LocalFileIO`, which drops the slash before the drive letter.
Why: a Spark run takes tens of seconds and was a black box in the demo; the Spark tables preview crashed on Windows (WinError 123).

## Open
- Where Spark runs: locally in-process (D64); Glue or EMR Serverless for AWS (D47). CLAUDE.md's engine line still names SDP; D63 and D64 chose our own runner on MERGE
- LLM provider: config chooses (D29); `anthropic` on the personal machine, `bedrock` on the organisation laptop
- Key for base: null-safe key chosen (D18); confirm on the first realistic sample
- Payout-balance rule: confirm on the first realistic sample
- Editor dependencies: approved; Tailwind, shadcn/ui, TanStack Query and TanStack Table are in (D26); React Hook Form, React Flow, Monaco and openapi-typescript come with week 3
- Raw YAML editing in the UI: read-only preview for now
- Role-based permissions: roles are shown (D47) but not enforced
- Engines for Kafka and Salesforce sources (D53): which runtime reads them (Spark streaming, AppFlow to landing, a Pub/Sub client); CDC files run (D61)
- Run control and controls (D63): metadata database choice, backfill replay, late-arriving versions, whether `header__timestamp` is UTC in the real Qlik files
- Other file formats for File based sources (JSON, Parquet, fixed width)
- Sample upload size limit, and how long samples are kept
