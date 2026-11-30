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
Dependency: the official Anthropic Python SDK as optional extras, approved by the person: `pip install -e ".[ai]"` (Anthropic API) or `".[ai-bedrock]"` (Bedrock). The base install does not need it.
Why: the demo is due within a day, so a single validated call in core is the shortest safe path; the person reviews every draft in the editor, and nothing the model returns is published without Approve and Publish. Strands, the MCP server and the agent loop are not needed for this step.
Not done: AI naming of new columns in a schema-change draft (they still arrive as optional strings named by rule); the `agent_action` log; a job with progress instead of a synchronous request.
Revisit: move the drafter behind the MCP server and the onboard agent in week 4, keeping this validation and fallback.

## D30. UI-edited LLM settings live in a gitignored `settings.local.yaml`, layered over `config.yaml`
The Settings page writes provider, model id, region, effort, timeout and AWS profile name to `settings.local.yaml` at the repo root (gitignored, outside `warehouse/` so a local reset keeps it). Precedence, lowest first: built-in defaults, `config.example.yaml`, `config.yaml`, `settings.local.yaml`, environment variables. The page shows each field's source, and fields set by an environment variable are read-only there. Settings are read on every call, so changes apply without a restart. `settings.ui_editable: false` in config makes the page read-only.
Why: `config.yaml` is hand-edited and commented; rewriting it from the UI would drop comments and mix hand edits with UI edits. A separate file keeps both, and env vars still win, so a managed set-up can pin values. The AWS profile name is not a secret but is personal, so it stays out of the repo (CLAUDE.md asks for env vars or local config); `aws_profile_env` keeps working for people who prefer the env var.
Revisit if: people find two config files confusing; then the page could write `config.yaml` with a comment-preserving YAML writer (a new dependency).

## D31. Secrets are write-only in the UI; AWS credentials are never entered in PRISM
The Anthropic API key can be entered once on the Settings page; core writes it to `.env` under the env var named by `api_key_env`, sets it in the running process, and returns only whether it is set and its last four characters. For Bedrock, PRISM stores only the profile name and region; the AWS SDK resolves credentials from the AWS files or the SSO cache. Test connection checks the SDK, the credentials and one small model call, and reports a reason a person can act on (for example "run `aws sso login --profile <name>`"). Responses, logs and errors never contain keys, tokens, account ids or role ARNs. Writes are accepted only from the local machine.
Why: the organisation laptop reaches Claude through Bedrock with a profile, so nothing secret needs to pass through PRISM there; on a personal machine the key has to live somewhere, and `.env` is already the gitignored home for secrets.
Revisit: an OS keychain (`keyring` package, needs approval) instead of `.env` if keys must not sit in a plain file.

## D32. Navigation is domain, then source system, then object
The sidebar shows a domain switcher, the active domain's source systems with health dots, and recent objects; it never lists every object. New pages: a domain page with a source systems table and a cross-system "Needs attention" list, and a source system page whose Objects tab is a searchable, filterable, multi-select table with bulk actions. Breadcrumbs follow the same hierarchy, object routes stay as they are, and list filters live in the query string. Ctrl+K opens a command palette backed by one core search function, shared with the MCP tool `search_catalog`. The palette uses `cmdk` if approved.
Why: one domain can have several source systems with tens of objects each (one example has about 90 objects across four systems); a flat object list stops being usable well before that.

## D33. Connector type decides the shape of an object's source block
`connector` is `file_csv | jdbc | cdc` on source systems and object specs; the object's `source` block is a Pydantic union chosen by it (`file_csv`: location and file pattern; `jdbc`: source schema, table and extract mode with an optional watermark column, with the connection named on the source system by `connection_ref`; `cdc`: location, file pattern, the operation column and its values, and a sequence column, mapped onto the landing column `op_type`). Objects gain optional `group` and `tags` for filtering. Existing specs validate unchanged. Only `file_csv` runs in the prototype engine; the others are specs, navigation and onboarding until engine support is agreed, since CLAUDE.md scopes the prototype to the Adyen CSV.
Why: connector-specific fields in one flat block would leave most fields meaningless for most objects and let invalid combinations validate.

## D34. Specs are grouped by source system on disk
Object specs move to `specs/<domain>/<system>/<object>.yaml`; `_domain.yaml` stays at the domain level. The loader reads the old and new layouts during the move. Object names stay unique per domain, so routes and table names do not change.
Why: about 69 specs from one system in a shared folder are hard to review and hard to find in Git; the folder layout then matches the navigation.

## D35. Bulk onboarding drafts many objects at once and reviews them in one grid
The bulk wizard takes a column metadata export for `jdbc` systems (the shape of `information_schema.columns`), or several sample CSVs for file systems, drafts each object with the rule-based drafter, and shows a review grid with each draft's status, key and column count. Valid drafts can be approved and published in a batch; each object keeps its own spec, draft and version, and any row opens in the spec editor. Draft with AI stays per object.
Why: onboarding 69 tables one wizard run at a time is not practical, and database metadata already gives types and primary keys, so rule-based drafts are close to right. One model call per table would be slow and costly for little gain.
Revisit: connect to the database directly to read metadata, once the prototype has a JDBC driver and network access to agree on.

## D36. Bedrock settings are SSO-first and lean on the AWS CLI and config file
Where there is no Anthropic API key, Claude is reached through Bedrock with an AWS IAM Identity Center (SSO) profile and a start URL. The Settings page picks an existing profile or creates an SSO profile (session name, start URL, SSO region, account id, role name, default region), showing the exact block it will append to the AWS config file and writing it only after confirmation; it never edits existing profiles. "Sign in with SSO" runs `aws sso login --profile <name>` as a background job and shows the device code; without the AWS CLI it shows the command to run. Session status comes from the expiry time in the SSO token cache, and Test connection treats an expired session as a credentials failure with a Sign in button. API key fields appear only for the `anthropic` provider.
Why: SSO is how the organisation laptop reaches Bedrock, sessions expire every few hours, and an expired session is the most likely cause of a failed AI draft. Using the AWS CLI and the standard AWS config layout means PRISM never handles passwords or tokens, profiles also work for the AWS CLI and other tools, and no new Python dependency is needed. Start URLs, account ids and role names are organisation details, so they live only in the AWS config file on the machine and never in PRISM's files or the repo.
Revisit: a built-in device flow (boto3 SSO OIDC) if the AWS CLI cannot be installed on the laptop.

## D37. Onboarding ends at the datalake; base and master are derived models
A source object spec covers landing, staging and datalake: one delivered file or table, loaded as it is, with its checks. Base and master tables are model specs built from one or more catalog objects, possibly from several source systems or domains. Onboarding can still create a 1:1 base model so a single file can reach base in one step, and existing specs with a `base` block load as a source spec plus a generated 1:1 model.
Why: in practice files load to the datalake directly, and base often joins several files from one source, or objects from other catalogs. One spec per file cannot express that. Separating the two keeps source onboarding simple and gives base its own design step.
Scope: master is out of scope in CLAUDE.md; the model spec names it, but building master tables waits for the person's go-ahead.

## D38. Models are designed in their own screen, by mapping rules or SQL
A model spec lists its inputs by catalog reference and builds either by `mapping` (joins, filters, column expressions, edited in a form) or by `sql` (one SELECT naming inputs by alias). The model designer is a separate screen: pick the target, select inputs from the catalog into a selection tray (checkout style), build by mapping or SQL (with optional AI suggestions), preview with join warnings (fan-out, unmatched rows, duplicate keys), set key, history and tests, then approve and publish through the same lifecycle as source specs. A mapping can be converted to SQL, not back. Lineage comes from the mapping or the parsed SQL.
Why: rule-based mappings cover most base tables and keep lineage exact; SQL covers the rest without inventing a rule language. A separate screen matches how the work is split: onboarding a source and designing a model are different jobs, often by different people.

## D39. Every business rule is a SQL boolean expression the engine evaluates
Business rules no longer need a hand-written check in the engine's registry. Each rule is a SQL boolean expression evaluated per row on its layer (datalake for source objects, output for models); false rows fail the rule, with sample rows. Rules that do not parse or name unknown columns fail validation, so they cannot be published. `to_confirm` rules warn (D21). The named check `batch_balances_to_payout` keeps working until it is rewritten as SQL. Proposed dependencies: DuckDB to run SQL over the local Iceberg tables, and `sqlglot` to parse rules and SQL models; both to approve.
Why: rules drafted by AI (D29) were shown on the Tests tab but reported as "not implemented yet; skipped", so they never affected a run. Making SQL the one rule format closes that gap for AI and hand-written rules alike, and the same evaluation serves model tests.

## Open
- Where Spark runs (Docker or a cloud sandbox); the Spark/SDP engine follows the local engine (D19)
- LLM provider: config chooses (D29); `anthropic` on the personal machine, `bedrock` on the organisation laptop
- Key for base: null-safe key chosen (D18); confirm on the first realistic sample
- Payout-balance rule: confirm on the first realistic sample
- Editor dependencies: approved; Tailwind, shadcn/ui, TanStack Query and TanStack Table are in (D26); React Hook Form, React Flow, Monaco and openapi-typescript come with week 3
- Raw YAML editing in the UI: read-only preview for now
- Approver identity with no logins: display name from an env var
- Sample upload size limit, and how long samples are kept
- Where UI-edited LLM settings live: `settings.local.yaml` over `config.yaml` proposed (D30)
- Command palette dependency: `cmdk` proposed, to approve (D32)
- Engine support for `jdbc` and `cdc` runs: outside today's scope (D33)
- SSO sign-in through the AWS CLI, or a built-in device flow if the CLI is not allowed on the laptop (D36)
- Master models: in the model spec, but a scope change to build (D37)
- DuckDB and `sqlglot` for SQL rules and SQL models (D39)
- Whether the AWS CLI is allowed on the organisation laptop (D36)
