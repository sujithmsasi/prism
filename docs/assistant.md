# PRISM assistant

The assistant is a chat panel that opens from any page (the **Ask PRISM** button in the header, or Ctrl+I / Cmd+I). It answers questions about the workspace and about PRISM itself, explains what is on the page, finds out why something failed, and suggests changes. Decision: D100.

## What it does

- **Knows the page.** Each question carries the page's route: page, domain, object, source system, model, run group, tab or settings section. On an object page or in the spec editor, core adds the live spec. The panel shows this as a chip above the input box ("adyen_settlement_detail · Runs"); the person can leave it out for a question.
- **Looks things up with read-only tools.** Core runs the tools; the model only asks for them. A question can take up to eight rounds of lookups.

  | Tool | Reads |
  | --- | --- |
  | `search_catalog` | Domains, source systems, objects and columns by name or description |
  | `list_domains`, `domain_overview` | Domains, systems, objects with health and last run, models, run groups, what needs attention |
  | `get_object` | Live spec YAML, health, last run, tests, open schema changes, open draft, rows, run group, models using it |
  | `list_runs`, `get_run_log` | Runs with failed checks and samples; a run's saved progress log |
  | `list_schema_changes` | Detected schema changes and their review decision |
  | `get_model`, `get_run_group` | A model's YAML, SQL and runs; a run group's members, plan, problems and runs |
  | `read_app_log`, `recent_activity` | PRISM's own log (redacted, as on the App logs page); the activity log |
  | `search_docs`, `read_doc` | `docs/` (decisions included) and `skills/`, by keywords and by section |
  | `search_knowledge`, `read_note` | The approved knowledge notes, never a draft or a retired note (D225, `docs/knowledge.md`) |
  | `list_query_tables`, `query_data`, `check_requirement` | The domain's local tables; one read-only SELECT; a requirement checked with a SELECT and an expectation, shown as a check card (D102, `docs/query-panel.md`) |

- **Proposes, never applies.** `propose_spec_change` takes the complete new YAML for an existing object. Core validates it with the spec model, refuses a rename or an unchanged spec, and returns the change class (compatible or breaking, D16) and a unified diff. The panel shows a proposal card with the diff. Nothing is saved until the person presses **Save as draft and review**: core then saves the proposal as the object's draft and the spec editor opens on it, where it is reviewed, approved and published as any other draft (D27). Saving is refused when the object already has a draft with edits, so a proposal never overwrites someone's work. The save is recorded in the activity log (`assistant_draft`).
- **Suggests next steps as links.** `suggest_next_step` adds a button that opens the page where the person can act (Runs, the editor, a schema change review, Settings, App logs). The assistant cannot run, save, approve, publish or delete anything.
- **Works without a model.** When the LLM connection is not set up or fails before any lookup, the panel says why, links to Settings > LLM connection, and shows the docs sections that match the question.

## How it is built

- `prism/core/assistant.py` holds the system prompt, the tool definitions, the tool loop, docs search, links and the save-as-draft step. `prism/core/llm.py` gained `converse`, one Messages API call with tools, sharing the error mapping of `complete` (Anthropic API key, or Bedrock through the AWS SSO profile, D29/D40). Thinking blocks and tool calls are passed back unchanged within a question; the tool results of one round go back in one message.
- API: `POST /api/assistant/chat` (transcript and page context in; reply, steps, proposals and links out), `GET /api/assistant/suggestions?page=`, `POST /api/assistant/proposals/draft`.
- UI: `web/src/assistant/` (panel, page context, a small Markdown renderer that builds React elements and links only app routes and `https://`). The transcript lives in the browser session (`sessionStorage`); the server keeps nothing. On wide screens the panel docks beside the page; on narrow screens it overlays it.
- Limits: 20 earlier messages, 8,000 characters per message, 12,000 characters per tool result, 8 rounds per question. The system prompt and tool list come first and are marked for prompt caching.
- Safety: tool results are data from the workspace and the prompt says so; app log lines are redacted; the settings tools are not exposed, so keys, tokens and connection strings never reach the model. Docs are read only from `docs/` and `skills/` by the paths that search returns.

## Not in this slice

- Streaming answers token by token. The panel shows "Looking into it" with a timer, then the whole answer.
- Proposals for models, run groups and new objects (only existing objects' specs today).
- Saved conversations, feedback on answers, and a per-user history.
- A LUMEN page inside PRISM (LUMEN versions and their capabilities, D90); the assistant would read the same manifest.

## Future: PRISM as an MCP server

The plan always had an MCP server (`prism/mcp`, "MCP server" in `docs/plan.md`) so that Claude Code, Claude Desktop and the organisation's own agents can use PRISM. The assistant's tools are the natural start: the same read-only lookups, defined once in core.

- **One tool registry in core.** Move the assistant's tool definitions and their functions into a registry that both the panel and `python -m prism.mcp` serve, so the UI, the assistant and outside agents never disagree (D2). Each tool keeps its read-only or draft-only label.
- **Tools.** The assistant's read-only tools, plus the plan's `preview_data` (up to 50 rows from one layer), `profile_file` and `get_lineage` when lineage exists. Write tools stay limited to drafts: `draft_spec` saves a draft for a person to review; approve and publish stay in the UI. `run_pipeline` only on local and dev.
- **Resources and prompts.** Specs, models and run groups as resources (`prism://specs/<domain>/<object>`), docs and decisions as resources; prompts such as "explain this failure", "review this spec" and "draft a business rule".
- **Transport and access.** Stdio for a local workspace first (registered with `claude mcp add`); later streamable HTTP behind the organisation's sign-in, with a read-only identity by default. Every call logged with the caller, tool and result summary (`agent_action` in the plan).
- **Uses beyond PRISM.** IRIS reading a release's specs and evidence; LUMEN's own MCP server exposing its capability catalogue; the organisation's Bedrock agents answering "what feeds this table". In the other direction, the assistant can become an MCP client of the Jira and Confluence servers already planned for drafting (D85), to answer with the story behind an object.
