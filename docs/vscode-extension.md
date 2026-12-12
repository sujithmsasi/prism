# PRISM in VS Code and Cursor: extension design

A plan, not built yet (D146). One extension that works in VS Code and in Cursor. It gives data engineers PRISM inside
their editor. Analysts, stewards and product owners keep using the web app. Both talk to the same PRISM API, so a draft
saved in the editor shows up in the web app straight away, and the other way round.

## The short answer

- **What it is.** A side bar with the domain tree, checks and autocomplete while you type a spec, Run, Query and Verify
  commands, and the web app's own pages opened inside editor tabs where a form or a flow already works well.
- **How it works.** The extension is a thin front end, like the web app (D2, D15). It calls PRISM's FastAPI server on
  `localhost`. If no server is running, it can start one with the repo's own Python. It never talks to the warehouse,
  DuckDB, Spark or the LLM itself.
- **AI.** Every AI feature still runs inside the PRISM server, so the Bedrock setup on the Windows laptop works as it
  is. The extension needs no API key, and it does not use the editor's own AI for PRISM features. Calls stay in the AI
  use log (D145), with masking applied by the server once it is built (D140).
- **Size.** About six weeks for a first version, in six slices. PRISM's own work does not wait on it.
- **Packaging.** A `.vsix` file first: it installs in both VS Code and Cursor. A private marketplace comes later if the
  organisation runs one.

## 1. Who it is for and what they do in it

| Person | Where they work | Why |
|---|---|---|
| Data engineer | VS Code or Cursor, with the extension | Lives in the editor with git, SQL and the terminal; wants specs, SQL, runs and queries in one place |
| Analyst, product owner | Web app | Describes a need in a Request (D134), reads results; no editor needed |
| Data steward, viewer | Web app | Reviews, approves and reads |

What a data engineer does with it, in order of how often:

1. Find an object, model, workflow, run group or request in the side bar, and open it.
2. Change a spec or a model's SQL, with errors shown while typing, and save it as a draft.
3. Run it locally and watch the run.
4. Query the output.
5. Check a request (Verify), see the draft against the published version, approve or publish.

## 2. How the pieces connect

```
VS Code or Cursor
+------------------------------------------------------------------+
| PRISM extension (TypeScript, runs in the editor's extension host) |
|  side bar tree | spec checks | commands | status bar | web tabs   |
+------------------------------|-----------------------------------+
                               | HTTP to localhost (or a shared URL later)
                               v
                 PRISM server: `python -m prism serve` (FastAPI)
                 the same server and API the web app uses
                               |
           prism/core, connectors, engine (DuckDB, PyIceberg, Spark), LLM (Bedrock or Anthropic)
```

### 2.1 Talk to a running server, or start one

The extension reads `prism.serverUrl` (default `http://localhost:8000`; it follows `PRISM_PORT` from the workspace's
`.env` when that is set). On start it calls `GET /api/health`:

- **A server answers.** Use it. Several editor windows share one server.
- **Nothing answers, and `prism.startServer` is `ask` (default) or `always`.** Start `python -m prism serve` in the
  workspace folder. Python comes from `prism.pythonPath`, else the interpreter chosen in the Python extension, else
  `.venv` in the repo, else `py` on Windows and `python3` elsewhere. Server output goes to a **PRISM server** output
  channel. The extension stops only a server it started itself, when the last window closes.
- **The port is taken by something that is not PRISM.** Say so plainly, name the port, and point to the setting.

The status bar shows one item: `PRISM: connected`, `PRISM: starting`, `PRISM: not running` or `PRISM: sign in`.
Clicking it opens a short menu (start, stop, open the web app, sign in, show server output).

### 2.2 The API contract

- The extension calls the same routes the web app uses. No route is added only for the extension, except the small
  ones listed in section 4.
- `GET /api/health` gains `api_version` (a whole number raised when a route the extension uses changes in a way that
  breaks it). The extension states the lowest version it supports. If the server is older or newer than it can handle,
  it says which side to update, and keeps the web tabs working.
- The extension's TypeScript types are generated from FastAPI's `/openapi.json` with `openapi-typescript` (already
  approved for `web/`). The extension's own CI job checks them. PRISM's `make verify` does not, so a route change in
  PRISM never fails PRISM's checks because of the extension.

### 2.3 Where the code lives

`editors/vscode/` in this repo, with its own `package.json`. Same repo, so the extension and the API change in one pull
request when they must. Separate folder and CI job, so the extension's build never blocks the app's. It follows the
same rules as `web/`: no logic of its own, no rule copied from core (D10), plain English on every screen (D142), and
nothing company-specific (no publisher name, host or account in code; they come from settings).

## 3. Native parts and reused web pages

Rule: build it natively only when the editor gives something the web app cannot (files, git, problems list, diff,
CodeLens, hover, search across files). Everything else opens the existing React page in an editor tab.

### 3.1 Native

| Part | What it does | API it uses |
|---|---|---|
| Side bar tree | Domains > source systems > objects (D42), with ingestion method badges (D104). Under each domain: Models (Base, Master, Mart, D132), Workflows, Run groups, Requests (grouped by stage). Counts and last run status as in the web side bar. Right-click: Open, Run now, Query output, Open in web app. | `/api/domains`, `/api/domains/{d}/sidebar`, `/models`, `/workflows`, `/run-groups`, `/requests` |
| Spec checks and autocomplete | Red underlines, hover help from each field's description, and autocomplete for object, domain, model, workflow and run group specs. See 3.3. | `/api/spec-schema` (extended), `/api/spec/preview` |
| Drafts as files | Open an object or model as `prism:/<domain>/<name>.yaml`. Saving writes a PRISM draft, the same draft the web editor writes. | `/api/objects/...`, `/api/drafts/...` |
| Compare with published | VS Code's own diff: draft on the right, published on the left. | the same |
| Approve and Publish | Commands on a draft, shown only to roles that can do them (D47). Publish to the domain repo stays in the web tab, because it shows the PR preview (D86). | `/api/drafts/{id}/approve`, `/publish` |
| Run now | CodeLens above a spec ("Run now · Runs · Open in PRISM"), and a command. A notification shows progress. The run log streams into a **PRISM runs** output channel. | `/api/objects/.../runs`, `/api/run-logs/{id}` |
| Query | Select SQL in any `.sql` file or a model's SQL and run **PRISM: Run query**. Results open in the Query tab (web page, 3.2) for that domain. Read-only, with the same limits as the query panel (D102). | `/api/domains/{d}/query` |
| Format SQL | Format a model's SQL the way PRISM does. | `/api/models/format-sql` |
| Hover on model SQL | Column name, type and description from the model's inputs. Lineage (where a column comes from) is added once `prism/core/lineage.py` is built (D101). | `/api/domains/{d}/model-inputs`, lineage route later |
| Problems list | Failed checks from the last Verify and from spec checks, with a link to the line. | request and spec routes |
| Status bar | Server state, and the AI connection state. "AI: sign in to AWS" starts the same SSO sign-in as Settings > LLM connection. | `/api/settings/llm/status`, `/api/settings/llm/sso-login` |

### 3.2 Reused web pages (webviews)

These open the running server's own page in an editor tab, so there is one copy of each page and it always matches the
server's version.

| Page | Why it stays a web page |
|---|---|
| Request (all eight stages, conversation, Verify, Fix with agent) | A long flow with cards, choices and previews (D134 to D144). Rebuilding it would double the work for every change. |
| Object page tabs (runs, data, tests, schema changes) | Tables and charts already done well. |
| Onboarding wizard (source type first, D53) | A step-by-step form. |
| Model designer and Steps (D115) | Visual builder and preview. The SQL itself can also be edited natively. |
| Workflow graph (D117), Run group editor (D91) | Drawn graphs. |
| Query tab (D102) | Result table, saved queries, tables by layer. |
| Publish to domain repo (D86) | Shows the PR preview and checks. |
| Settings, AI use, App logs | Rarely opened; no reason to copy. |

**How a page is shown.** The tab holds a frame that loads `http://localhost:<port>/#<route>&embed=1&theme=dark`.
Routes are hash routes already (`web/src/router.ts`), so every page above has an address. With `embed=1` the web app:

- hides its own side bar and top bar, because the editor has its own;
- takes light or dark from the editor's theme (D137 has both);
- sends a message to the editor when a link points to another page, so the extension opens the right tab or file
  instead of moving inside the frame;
- uses the sign-in token the extension passes in by message, not a cookie (see section 5).

One tab per page type is reused, so many open objects do not each keep a full React app in memory.

### 3.3 Spec checks: JSON schema first, a language server only if needed

- **Step 1: JSON schema through the YAML extension.** The extension depends on the Red Hat YAML extension (on both the
  VS Code Marketplace and Open VSX). It registers a schema provider that picks the schema by the file's contents:
  `object:` is an object spec, `model:` a model, and so on. This works for the repo's `specs/` folder, for domain
  repositories that hold published specs, and for `prism:` drafts. Today `GET /api/spec-schema` returns object and
  domain specs only. Models, workflows and run groups are added in core (`spec_io.json_schema`), so `prism schema`,
  the web app and the extension all read one schema.
- **Step 2: checks that need more than one file.** Some rules need the whole domain: the source system exists in
  `_domain.yaml`, a model's inputs exist, a run group member exists, key columns appear in `columns`. On save (and after
  a short pause while typing) the extension sends the text to the server's preview route and shows what comes back as
  problems. The rules stay in core.
- **A full language server** (our own process speaking the Language Server Protocol) is not planned. It is worth it
  only if step 2 is too slow on the Windows laptop, or if other editors (JetBrains, Neovim) need the same checks.

### 3.4 Repo files and drafts: one way to change a spec

The repo's `specs/` folder is the baseline. A version published from PRISM wins over it (lifecycle, D11 and D27).
If the extension also let people save repo files as the real change, there would be two places to change a spec and
they would drift. So:

- Changes go through PRISM drafts (`prism:` files). The draft names its author, the steward approves, Publish opens the
  domain repo PR, and IRIS gates the deployment. This is the same path as the web app.
- Repo `specs/` files still get checks and autocomplete. If PRISM has a newer published version than the repo file,
  the editor shows a notice at the top of the file with **Open the PRISM version**.
- A command **Save this file as a PRISM draft** turns a repo file edit into a draft, for people who started there.

## 4. Small server and web changes it needs

Each one is added in the slice that needs it, with its own tests, and changes nothing for the web app when not used.

| Change | Where | Slice |
|---|---|---|
| `api_version` in `/api/health` | core `catalog.health` | 1 |
| Accept `Authorization: Bearer <token>` as well as the cookie, and return the token from `/api/auth/login` | core `auth`, API middleware | 1 |
| A local editor token: `prism serve` can read `PRISM_EDITOR_TOKEN`, so a server the extension starts trusts it without the demo password | core `auth`, CLI | 1 |
| `embed=1` and `theme=` in the web app, plus the link message | `web/src/App.tsx`, router | 2 |
| Allow the editor's frame to load the app (a `frame-ancestors` rule for `vscode-webview:` and Cursor's origin, and nothing else) | API static file headers | 2 |
| JSON schema for models, workflows and run groups | core `spec_io` | 3 |
| Domain-wide check of an unsaved spec text, if `/api/spec/preview` does not already cover it | core | 3 |
| Lineage route | core `lineage.py` (D101) | after D101 is built |

## 5. Sign-in

- **Today (demo sign-in, D47).** **PRISM: Sign in** asks for a user and the demo password, calls `/api/auth/login`, and
  keeps the token in the editor's secret storage (Windows Credential Manager on Windows). Every call sends it as a
  bearer token. The same token is passed to web tabs by message. A cookie is not used inside the frame, because the
  editor's frame sits on another origin and browsers may block its cookies.
- **A server the extension started.** It gets a random `PRISM_EDITOR_TOKEN` and signs in as the user in
  `prism.defaultUser` (default `engineer`). No password prompt on a laptop where the person runs everything themselves.
- **Later, single sign-on (OIDC).** When PRISM gets real access control (D140 puts it before any shared deployment), the
  extension uses the editor's built-in Microsoft sign-in (or the organisation's provider) to get a token for PRISM and
  sends that instead. The server checks it. Nothing else in the extension changes.
- **Roles.** The server decides what a role may do. The extension only hides buttons a role cannot use, so the screen
  matches what the server will accept.

## 6. AI on the Windows laptop with Bedrock

- The extension never calls an LLM. Drafting, the assistant, Requests and Fix with agent run in the PRISM server, which
  reads `llm.provider: bedrock`, the model id, region and AWS SSO profile from `config.yaml` (D29).
- When the AWS sign-in has expired, the status bar shows **AI: sign in to AWS**. It starts the server's SSO sign-in
  and opens the AWS page in the browser, the same as Settings > LLM connection.
- Copilot or Cursor's own AI is not used for PRISM features. One AI path keeps one log (D145), one set of writing rules
  (D142) and one place to mask data (D140).
- Later, PRISM's MCP server (slice F of D140, not built) can let an editor's agent call PRISM's read-only tools. That is
  separate work and needs its own decision.

## 7. Packaging and install

| Step | How | Works in |
|---|---|---|
| Build | `npx @vscode/vsce package` in `editors/vscode/` makes `prism-<version>.vsix`. Bundled with esbuild into one file. | |
| First version | The `.vsix` is attached to a GitHub release of this repo. Install with **Extensions: Install from VSIX**. | VS Code and Cursor |
| Organisation install | VS Code's Private Marketplace (for organisations on GitHub Enterprise), or a self-hosted Open VSX registry. | Private Marketplace: VS Code only. Open VSX: Cursor and VS Code |
| Updates | The extension checks the release version on start and says when a newer one exists. No silent installs. | both |

- `engines.vscode` is kept at a version Cursor also supports. Cursor's base often runs a few months behind VS Code.
  The extension uses no proposed APIs.
- The publisher id and display name come from the build settings, not the code, so the organisation can publish it
  under its own name later (company-free rule).
- Telemetry: none. The Red Hat YAML extension has its own telemetry setting; the README says how to turn it off.

## 8. Slices

Each slice is one pull request into `feature/prism-demo`, with tests, and leaves the app working without the extension.

| # | Slice | What a data engineer can do after it | Rough size |
|---|---|---|---|
| 1 | Connect | Install the `.vsix`, see server status, start and stop the server, sign in. Server: `api_version`, bearer token, editor token. | 1 week |
| 2 | Find and open | Browse the domain tree, models, workflows, run groups and requests; open any of them in a web tab. Web: embed mode. | 1 week |
| 3 | Edit specs | Type a spec with checks and autocomplete, save as a draft, compare with published, approve, publish. Core: schemas for every spec kind. | 1.5 weeks |
| 4 | Run and query | Run now from the spec, watch the log, run SQL from any file, format model SQL. | 1 week |
| 5 | Requests and hover | Problems list from Verify, hover help on model SQL; lineage on hover once D101 is built. | 1 week |
| 6 | Package and pilot | CI builds the `.vsix`, tested in VS Code and Cursor on Windows, README and a short guide. | 0.5 week |

About six weeks for one engineer. Slices 1 and 2 are already useful on their own.

**Not in the first version:** onboarding as a native form, a native workflow graph, a full language server, JetBrains,
offline use without a server, and the editor's AI calling PRISM (needs the MCP server).

**Tests.** Pure logic (tree building, schema picking, route building) with Vitest, the same as `web/`. Editor
behaviour with `@vscode/test-cli` running a real VS Code against a PRISM server started on sample data. The server
changes get pytest tests. Windows runs are recorded in each slice's test record, as for `make verify` (D105).

## 9. Risks

| Risk | What we do about it |
|---|---|
| Two places to change a spec drift apart | Changes go through PRISM drafts only (3.4); repo files show a notice when PRISM is newer. |
| The extension and server versions do not match | `api_version` check with a plain message; web tabs always come from the server, so they always match it. |
| The editor frame cannot load the app or keep the sign-in | Bearer token by message instead of cookies; a tight `frame-ancestors` rule; checked in slice 2 on Windows, VS Code and Cursor. |
| A company proxy catches `localhost` calls | Calls to the server skip the editor's proxy setting for `localhost` and `127.0.0.1`; the README names the `no_proxy` setting. |
| The org laptop blocks side-loaded extensions | Ask IT early (open question 1); fall back to the Private Marketplace. |
| Slow start on the Windows laptop (Python, Spark warm-up) | Start the server once and share it; the status bar shows "starting"; nothing waits on Spark until a Spark run is asked for (D125). |
| Cursor lags behind VS Code | Keep `engines.vscode` low, no proposed APIs, test every release in Cursor. |
| The extension grows into a second web app | The rule in section 3: native only where the editor adds something. A new native screen needs a decision. |
| Extension work slows PRISM work | Separate folder, separate CI job, not part of `make verify`; server changes are small and additive. |

## 10. Open questions

1. May the org laptop install extensions from a `.vsix`, and is Cursor allowed there? Decides the install path. Owner:
   platform owner.
2. Does the organisation run VS Code's Private Marketplace or an Open VSX registry? Owner: platform owner.
3. Is the Red Hat YAML extension allowed? If not, slice 3 needs its own small schema checker. Owner: platform owner.
4. Should changes ever be saved straight to repo files, with git as the approval, for engineers only? Proposed: no
   (3.4). Owner: domain owner.
5. When does PRISM get single sign-on? Decides when the extension can point at a shared server. Owner: platform owner.
6. Should an editor's own agent (Copilot, Cursor) reach PRISM through the MCP server? Owner: platform owner, with the AI
   readiness work (D140).
7. Publisher id and display name for the organisation's marketplace. Owner: platform owner.
