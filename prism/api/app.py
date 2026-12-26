"""FastAPI app. Thin: every route calls prism.core (catalog, modelling, ...) and nothing else."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictInt, ValidationError

from prism.core import (
    activity,
    ai_log,
    app_log,
    assistant,
    auth,
    aws_profiles,
    catalog,
    check_rewrite,
    domain_publish,
    domain_repos,
    import_sources,
    jdbc_source,
    job_start,
    legacy_import,
    lumen_pins,
    lumen_releases,
    model_agent,
    model_steps,
    modelling,
    navigation,
    onboard,
    rest_source,
    run_groups,
    salesforce_source,
    settings_store,
    source_types,
    system_renames,
    workflows,
)
from prism.core import access, asset_locks, change_requests, evals, object_card, people, request_agent, sensitive_data
from prism.core import change_list, changed_check, code_lists, day_check, day_check_models, fill_history, freshness, glossary, glossary_agent, glossary_sheet, knowledge, lineage, live_model, register, table_format, work_items
from prism.core import query as query_ops
from prism.core import system_methods
from prism.core import domains as domain_ops
from prism.core.config import Settings, load_settings
from prism.core.lifecycle import LifecycleError
from prism.core.model_spec import format_sql
from prism.core.spec_io import json_schema


class RunRequest(BaseModel):
    sample: str | None = None  # a synthetic sample name, or "upload:<sample id>"
    force: bool = False
    business_date: date | None = None  # etl_business_date of the run; default today (UTC), earlier = backfill
    engine: str | None = None  # local (default) or spark (D64)
    log_id: str | None = None  # the client's id for this run's live log, polled at /api/run-logs/{log_id} (D65)
    to: str | None = None  # "staging": stop after the staging tests, and the rows wait there (D212)


class LoadWaitingRequest(BaseModel):
    engine: str | None = None
    log_id: str | None = None


class DayCheckRequest(BaseModel):
    business_date: date | None = None  # default today (UTC)
    tables: list[str] | None = None  # only these; default every table of the domain
    engine: str | None = None  # local or spark; default the engine of each table's last load


class RenameRequest(BaseModel):
    new_name: str


ListChoices = dict[str, Literal["table", "text", "leave_out"]]


class JsonProfileRequest(BaseModel):
    records_path: str | None = None
    kind: str | None = None
    lists: ListChoices | None = None


class OnboardRequest(BaseModel):
    domain: str
    system: str
    object: str
    sample_id: str
    use_ai: bool = False
    records_path: str | None = None  # a JSON sample: where its records are, and which kind to load (D178)
    kind: str | None = None
    lists: ListChoices | None = None  # and what becomes of each list, by its path; * is any other list


class SpecPreviewRequest(BaseModel):
    spec: dict[str, Any]
    compare_to: str | None = None  # "<domain>/<object>" of the published spec to label the change against


class DraftStart(BaseModel):
    source_event: str | None = None


class DraftSave(BaseModel):
    spec: dict[str, Any]


class DraftApprove(BaseModel):
    confirm_breaking: bool = False
    checked: list[str] | None = None  # ids of the AI check list items the person ticked (D153)
    confirm_unseen: bool = False  # the source will send the new columns no file has yet (D190)


class GlossaryColumnSave(BaseModel):
    table: str
    column: str
    changes: dict[str, str | bool | None]  # a rule and its value; blank gives back the inherited or drafted one (D195)


class GlossaryTableSave(BaseModel):
    table: str
    values: dict[str, str | None]


class GlossaryTermSave(BaseModel):
    term: str | None = None  # the id of the term to change; blank adds one
    values: dict[str, str | list[str] | None]


class GlossaryTableAsk(BaseModel):
    table: str
    columns: list[str] | None = None  # blank: every column of the table
    still_right: bool = False  # keep the values of a column that is made in a new way


class KnowledgeNoteSave(BaseModel):
    id: str | None = None  # blank: a new note
    values: dict[str, Any]


class KnowledgeNoteAsk(BaseModel):
    id: str
    reason: str | None = None  # why a note is retired
    seen: str | None = None  # the hash of the draft that the person read, when they approve


class KnowledgeStarter(BaseModel):
    area: str


class GlossaryNameCheck(BaseModel):
    name: str
    term: str | None = None  # the term that has this name now


class LLMSettingsSave(BaseModel):
    values: dict[str, Any]


class ApiKeySave(BaseModel):
    api_key: str | None = None  # empty clears it; never returned


class LLMTest(BaseModel):
    values: dict[str, Any] | None = None  # unsaved form values to test before saving


class DomainRepoTest(BaseModel):
    values: dict[str, Any]  # a repository link from the domain form, saved or not


class TokenSave(BaseModel):
    token: str | None = None  # empty clears it; never returned


class DomainPublish(BaseModel):
    adapter: str | None = None  # empty: the routing rules choose (D86)
    link: str | None = None  # empty: the domain's link for the object's source system, else its default


class LumenPinSave(BaseModel):
    version: str | None = None  # empty or None: the job follows the domain's default LUMEN release (D96)


class JobStartSave(BaseModel):
    start: str | None = None  # orchestrator (default) or file_arrival (D113)
    datalake_every: StrictInt | None = None  # minutes; None: the datalake step runs right after staging (D213)


class LogLevelSave(BaseModel):
    level: str | None = None  # empty goes back to config.yaml (D89)


class ClientLog(BaseModel):
    level: str = "ERROR"
    message: str
    detail: str | None = None  # a stack trace or the failed call
    url: str | None = None


class SsoLogin(BaseModel):
    profile: str


class SignIn(BaseModel):
    username: str
    password: str


PUBLIC_FILES = {"favicon.svg"}


class DomainCreate(BaseModel):
    spec: dict[str, Any]


class DomainUpdate(BaseModel):
    owner: str
    description: str | None = None
    steward: str | None = None
    classification: str | None = None
    tags: list[str] = []
    repositories: list[dict[str, Any]] | None = None  # GitHub repositories (D86); left out keeps the current links


class ConnectionSave(BaseModel):
    url: str | None = None  # empty clears it; never returned
    details: dict[str, Any] | None = None  # or form fields: db_type, host, port, database, auth, username, password, options


class ConnectionTest(BaseModel):
    url: str | None = None  # an unsaved URL from the form; omitted tests the saved connection
    details: dict[str, Any] | None = None


class SystemCreate(BaseModel):
    name: str
    description: str | None = None
    url: str | None = None
    details: dict[str, Any] | None = None
    use_sample: bool = False


class SourceSystemCreate(BaseModel):
    name: str
    connector: str
    cdc_tool: str | None = None
    description: str | None = None


class SystemMethodCreate(BaseModel):
    connector: str
    cdc_tool: str | None = None


class ConnectorOnboard(BaseModel):
    domain: str
    system: str
    object: str
    source: dict[str, Any] = Field(default_factory=dict)  # connection details for the spec's source block
    columns: list[str] | None = None
    key: list[str] | None = None
    sample_id: str | None = None


class TableRef(BaseModel):
    schema_: str = Field(alias="schema")
    table: str


class TableImport(BaseModel):
    tables: list[TableRef]
    publish: bool = False  # approve and publish each draft
    run: bool = False      # and run it (needs publish)


class SalesforceConnection(BaseModel):
    details: dict[str, Any] | None = None  # flow, instance_url, client_id, secrets...; empty clears; never returned


class RestConnection(BaseModel):
    details: dict[str, Any] | None = None  # {"base_url", "auth": {"flow", ...}, "ca_bundle"}; none clears it
    requests_per_minute: int | None = None
    path: str = ""  # test only: a path to read


class RestCurl(BaseModel):
    text: str


class RestSample(BaseModel):
    texts: list[str]  # one or more JSON answers, as text
    source: dict[str, Any] | None = None  # settings already in the form


class RestTry(BaseModel):
    source: dict[str, Any]
    key: list[str] | None = None
    sample_id: str | None = None  # the answer the page shows already


class RestDraft(BaseModel):
    object: str
    source: dict[str, Any]
    sample_id: str
    key: list[str] | None = None
    use_ai: bool = False
    lists: dict[str, Literal["table", "text", "leave_out"]] | None = None  # by path: what becomes of each list


class RestLists(BaseModel):
    sample_id: str
    lists: dict[str, Literal["table", "text", "leave_out"]] = {}
    key: list[str] | None = None
    time_zone: str | None = None


class SalesforceObjectRef(BaseModel):
    name: str
    api: str = "bulk_api"  # bulk_api | rest_api | appflow | pubsub_api
    object: str | None = None  # the PRISM object name; blank derives it from the Salesforce name
    extract: Literal["incremental", "full"] | None = None  # full: the whole object every run


class SalesforceImport(BaseModel):
    objects: list[SalesforceObjectRef]
    publish: bool = False  # approve and publish each draft


class SalesforceNamedConnection(BaseModel):
    name: str
    description: str | None = None


class SalesforceSignIn(BaseModel):
    instance_url: str
    client_id: str = ""  # blank: the consumer key in config salesforce.oauth.client_id
    client_secret: str = ""  # only with another app's key, when that app requires its secret


class ModelBody(BaseModel):
    spec: dict[str, Any]
    engine: str | None = None  # Verify on local (DuckDB, default) or spark (D66)
    log_id: str | None = None  # live log id, polled at /api/run-logs/{log_id}
    params: dict[str, Any] | None = None  # test values for a model's parameters (D115)
    earlier: dict[str, Any] | None = None  # saving: the model before its SQL or mapping was replaced (D197)
    keep_versions: bool = False  # saving: confirmed on the page that old versions stay in the table too (D214)


class SqlPartsBody(BaseModel):
    spec: dict[str, Any]
    edit: dict[str, Any] | None = None  # one change to make in the SQL first, see prism.core.sql_view.change


class LegacyImportBody(BaseModel):
    script: str
    model: str | None = None
    layer: str = "master"
    mapping: dict[str, str] | None = None  # physical table -> object or model name
    key: list[str] | None = None
    source: dict[str, Any] | None = None  # where the script was read from (D118)
    arguments: list[dict[str, Any]] | None = None  # a Glue job's own default arguments


class GlueJobPick(BaseModel):
    profile: str | None = None
    region: str | None = None
    name: str


class RepoFilePick(BaseModel):
    repo: str
    path: str


class CodeListBody(BaseModel):
    description: str | None = None
    values: list[dict[str, Any]]


class WorkflowBody(BaseModel):
    spec: dict[str, Any]


class WorkflowRename(BaseModel):
    spec: dict[str, Any]
    old: str
    new: str


class WorkflowRunRequest(BaseModel):
    engine: str | None = None
    business_date: date | None = None
    params: dict[str, Any] | None = None
    ignore_waits: bool = False
    start_at: str | None = None  # rerun this node and everything downstream
    log_id: str | None = None


class RunGroupBody(BaseModel):
    spec: dict[str, Any]  # the group as the form holds it: name, trigger, members, settings


class RunGroupRun(BaseModel):
    engine: str | None = None  # local (default) or spark
    business_date: date | None = None
    force: bool = False  # reprocess files already loaded
    inputs: dict[str, str] = Field(default_factory=dict)  # member -> Run now option; default landed or extract
    only: list[str] | None = None  # rerun just these members (Rerun failed members)
    log_id: str | None = None


class SqlText(BaseModel):
    sql: str


class ModelInputs(BaseModel):
    model: str = "new_model"
    layer: str = "base"
    inputs: list[dict[str, Any]]


class ModelAgentRequest(ModelInputs):
    skill: str
    prompt: str = ""


class AssistantChat(BaseModel):
    messages: list[dict[str, Any]]  # the panel's transcript: {role: user|assistant, content: text}, newest last
    context: dict[str, Any] | None = None  # the page: page, domain, object, system, model, group, tab, section


class ProposalDraft(BaseModel):
    domain: str
    object: str
    spec_yaml: str
    checked: list[str] | None = None  # ids of the check list items the person ticked (D153)


class FillHistory(BaseModel):
    """Fill the past of a model that keeps history (D217)."""

    first: date | None = None  # the first day; none: the first day of the datalake
    every: fill_history.Every = "day"
    engine: str | None = None


class QueryRun(BaseModel):
    sql: str
    limit: int = Field(default=200, ge=1, le=5000)
    engine: str | None = None  # whose tables: local (default) or spark (D64)


class SavedQueryBody(BaseModel):
    name: str
    sql: str
    kind: str = "domain"  # object, model or domain
    ref: str | None = None  # the object or model name
    description: str | None = None


class RequestCreate(BaseModel):
    text: str = ""
    model: str | None = None  # an existing model to change; empty for a new model
    story: str | None = None  # a Jira key to start from
    layer: str | None = None
    type: str | None = None  # the request type (D170); empty: Change for a model, else New asset


class LiveMartBody(BaseModel):
    values: list[str]
    key: list[str] | None = None  # left out: the key of the model that is followed
    where: str | None = None
    name: str | None = None


class RequestText(BaseModel):
    text: str


class RequestCheckQuery(BaseModel):
    sql: str


class RequestFix(BaseModel):
    option: str
    text: str | None = None
    checked: list[str] | None = None  # ids of the option's check list items the person ticked (D153)


class RequestFlagDecision(BaseModel):
    text: str
    change: bool = False  # queue the words as a change for the next rebuild (Build, Verify, Review)


class RequestAnswer(BaseModel):
    answer: str


class RequestHandOver(BaseModel):
    assignee: str | None = None  # D152: who takes the next stage; "" names no one, left out keeps the default


class RequestAssign(BaseModel):
    user: str = ""
    stage: str | None = None


class RequestSource(BaseModel):
    kind: Literal["text", "upload", "jira", "confluence"]
    name: str | None = None
    text: str | None = None  # .md or .txt content read in the browser
    ref: str | None = None  # Jira key or Confluence page id


class RequestCheck(BaseModel):
    result: Literal["passed", "failed"]
    note: str


class RequestPull(BaseModel):
    adapter: str | None = None
    repo: str | None = None


class RequestFileEdit(BaseModel):
    content: str
    note: str = ""


def _not_found(exc: catalog.NotFound) -> HTTPException:
    return HTTPException(status_code=404, detail=str(exc))


_http_log = logging.getLogger("prism.http")
# Polled every second or two by open pages: logged at DEBUG so INFO shows what people did, not the polling.
_QUIET = ("/api/logs", "/api/run-logs/", "/api/health", "/api/settings/llm/status", "/api/settings/llm/sso-login/",
          "/api/auth/me")


def _quiet(path: str) -> bool:
    return not path.startswith("/api/") or path.startswith(_QUIET) or path.endswith("/domain-repo/status")


@asynccontextmanager
async def _lifespan(app: FastAPI):
    app_log.attach_server_loggers()  # the web server set up its own loggers after create_app
    catalog.warm_up()  # load the table libraries in the background, not inside the first page after sign-in (D125)
    yield


_PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<style>body{{font-family:system-ui,sans-serif;background:#f5f6f8;color:#1f2933;display:flex;justify-content:center;
padding-top:12vh;margin:0}}main{{background:#fff;border:1px solid #d8dde3;border-radius:10px;padding:28px 32px;
max-width:440px}}h1{{font-size:18px;margin:0 0 10px}}p{{font-size:14px;line-height:1.5;margin:8px 0}}
a.button{{display:inline-block;background:#0b6bcb;color:#fff;padding:8px 16px;border-radius:6px;text-decoration:none;
font-size:14px;margin-top:10px}}.muted{{color:#66727f;font-size:12px}}</style></head><body><main>{body}</main>
{script}</body></html>"""


# The sign-in pages are never framed, cached or allowed to load anything but their own inline style and script.
PAGE_HEADERS = {"Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                           "script-src 'unsafe-inline'; frame-ancestors 'none'"}


def sign_in_page(result: dict[str, Any]) -> str:
    """The page the Salesforce login window lands on: tells the PRISM tab and closes itself."""
    import html

    ok = result.get("status") == "done"
    message = html.escape(str(result.get("message") or ""))
    payload = json.dumps({"type": "prism-salesforce-sign-in", "state": result.get("state"),
                          "status": result.get("status")}).replace("<", "\\u003c")
    # The callback is on localhost (D119); the PRISM tab may be open on 127.0.0.1, the same app on the same port.
    script = ("<script>try{if(window.opener){var l=window.location,t=[l.origin];"
              "if(l.hostname==='localhost'){t.push(l.protocol+'//127.0.0.1'+(l.port?':'+l.port:''));}"
              "t.forEach(function(o){try{window.opener.postMessage(" + payload + ",o);}catch(e){}});}"
              "}catch(e){}" + ("setTimeout(function(){window.close();},1200);" if ok else "") + "</script>")
    title = "Signed in to Salesforce" if ok else "Salesforce sign-in did not finish"
    body = (f"<h1>{title}</h1><p>{message}</p>"
            + ("<p class='muted'>This window closes by itself; you can also close it.</p>" if ok else
               "<p class='muted'>Close this window and try again from PRISM.</p>"))
    return _PAGE.format(title=title, body=body, script=script)


def demo_login_page(allow_url: str) -> str:
    """The demo org's stand-in for Salesforce's login and consent page (no real org, no password)."""
    import html

    body = ("<h1>Demo org: allow access</h1><p>This stands in for your org's Salesforce login page. In a real org "
            "you sign in with your Salesforce user here and allow PRISM to access the org.</p>"
            "<p><b>PRISM</b> asks to: access and manage your data (api), and perform requests at any time "
            "(refresh_token).</p>"
            f"<a class='button' href='{html.escape(allow_url, quote=True)}'>Allow as demo.user@example.com</a>")
    return _PAGE.format(title="Demo org login", body=body, script="")


def create_app(settings: Settings | None = None, web_dist: Path | None = None) -> FastAPI:
    settings = settings or load_settings()
    system_renames.migrate(settings)  # once: local data of the renamed seeded systems (D57)
    app = FastAPI(title="PRISM", version="0.1.0", lifespan=_lifespan)

    def obj(domain: str, name: str):
        try:
            return catalog.load_object(settings, domain, name)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    # Demo sign-in (D47): every request carries the signed-in user, if any, so drafts name their author.
    # Only with auth.enforce_api does the API refuse requests without a session.
    @app.middleware("http")
    async def session_user(request: Request, call_next):
        user = auth.user_from_token(settings, request.cookies.get(auth.COOKIE))
        path = request.url.path
        if (user is None and path.startswith("/api/") and not path.startswith("/api/auth/")
                and path != "/api/health"):
            cfg = auth.load_config(settings)
            if cfg.enabled and cfg.enforce_api:
                return JSONResponse({"detail": "Sign in first"}, status_code=401)
        token = auth.current_user.set(user)
        try:
            with asset_locks.web_call():  # changes made through the API meet the asset locks (D171)
                return await call_next(request)
        finally:
            auth.current_user.reset(token)

    # App log (D89): every request gets an id (X-Request-ID), is logged with its status and time, and an error
    # that escapes a route is logged with its traceback and answered with the id, so it can be found on the Logs page.
    @app.middleware("http")
    async def request_log(request: Request, call_next):
        rid = app_log.new_request_id(request.headers.get("x-request-id"))
        token = app_log.request_id.set(rid)
        started = time.perf_counter()
        method, path = request.method, request.url.path
        try:
            try:
                response = await call_next(request)
            except Exception as exc:  # noqa: BLE001 - logged with its traceback, answered as a 500
                _http_log.error("%s %s failed: %s: %s", method, path, type(exc).__name__, exc, exc_info=True)
                response = JSONResponse({"detail": f"Internal error: {type(exc).__name__}: {exc}", "request_id": rid},
                                        status_code=500)
            ms = (time.perf_counter() - started) * 1000
            status = response.status_code
            level = logging.ERROR if status >= 500 else logging.WARNING if status >= 400 else logging.INFO
            if level == logging.INFO and _quiet(path):
                level = logging.DEBUG
            _http_log.log(level, "%s %s -> %s in %.0f ms", method, path, status, ms)
            response.headers["X-Request-ID"] = rid
            return response
        finally:
            app_log.request_id.reset(token)

    @app.exception_handler(asset_locks.LockError)
    async def locked(request: Request, exc: asset_locks.LockError):
        """A change refused by an asset lock (D171), from any route: the message says who holds it."""
        _http_log.info("%s %s refused by a lock: %s", request.method, request.url.path, exc)
        return JSONResponse({"detail": str(exc), "request_id": app_log.request_id.get()}, status_code=409)

    @app.exception_handler(StarletteHTTPException)
    async def logged_http_error(request: Request, exc: StarletteHTTPException):
        """Log why a request was refused, with the core error's traceback behind it, and give the id back."""
        cause = exc.__cause__
        level = logging.ERROR if exc.status_code >= 500 else logging.WARNING
        if exc.status_code in (401, 404) and cause is None:
            level = logging.INFO
        _http_log.log(level, "%s %s refused (%s): %s", request.method, request.url.path, exc.status_code, exc.detail,
                      exc_info=(type(cause), cause, cause.__traceback__) if cause is not None else None)
        response = await http_exception_handler(request, exc)
        rid = app_log.request_id.get()
        if rid and isinstance(response, JSONResponse) and exc.status_code >= 400:
            body = json.loads(response.body)
            if isinstance(body, dict):
                body["request_id"] = rid
                response = JSONResponse(body, status_code=exc.status_code, headers=dict(exc.headers or {}))
        return response

    @app.get("/api/logs")
    def logs(after: int = 0, level: str = "DEBUG", q: str | None = None, request_id: str | None = None,
             logger: str | None = None, limit: int = 500) -> dict[str, Any]:
        return {**app_log.tail(after, level, q, request_id, logger, limit), "server_level":
                logging.getLevelName(logging.getLogger("prism").level)}

    @app.get("/api/logs/download")
    def download_log() -> FileResponse:
        path = app_log.log_file(settings)
        if path is None:
            raise HTTPException(status_code=404, detail="No log file yet")
        return FileResponse(path, media_type="text/plain", filename=path.name)

    @app.post("/api/logs/client")
    def client_log(req: ClientLog) -> dict[str, Any]:
        return {"logged": app_log.client_event(req.level, req.message, req.detail, req.url)}

    @app.get("/api/sensitive-data")
    def sensitive_data_scheme() -> dict[str, Any]:
        """The sensitivity labels in use and what the AI gets for each (D154)."""
        return sensitive_data.view(settings)

    @app.get("/api/ai-use")
    def ai_use(request: str | None = None, feature: str | None = None, limit: int = 200) -> dict[str, Any]:
        """The AI action log (D145): totals, totals by feature and the latest calls."""
        return ai_log.summary(ai_log.log_dir(settings), request=request or None, feature=feature or None, limit=limit)

    @app.get("/api/ai-evals")
    def ai_evals(limit: int = 20) -> dict[str, Any]:
        """Eval runs of the golden set, newest first (D166). Runs start from the command line: make eval."""
        return evals.view(settings, limit=max(1, min(limit, 200)))

    @app.get("/api/settings/logging")
    def logging_settings() -> dict[str, Any]:
        return app_log.view(settings)

    @app.put("/api/settings/logging")
    def save_logging_settings(request: Request, req: LogLevelSave) -> dict[str, Any]:
        if not settings_store.is_local_client(request.client.host if request.client else None):
            raise HTTPException(status_code=403, detail="Settings can only be changed from this machine")
        if not settings_store.ui_editable(settings):
            raise HTTPException(status_code=403, detail="Settings are read-only here (settings.ui_editable: false)")
        try:
            return app_log.set_level(settings, req.level)
        except app_log.LoggingSettingsError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/auth/config")
    def auth_config() -> dict[str, Any]:
        return auth.public_config(settings)

    @app.post("/api/auth/login")
    def sign_in(req: SignIn, response: Response) -> dict[str, Any]:
        try:
            user, token = auth.sign_in(settings, req.username, req.password)
        except auth.AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        hours = auth.load_config(settings).session_hours
        response.set_cookie(auth.COOKIE, token, max_age=int(hours * 3600), httponly=True, samesite="lax", path="/")
        activity.record(settings, "sign_in", user["name"], f"{user['name']} signed in", role=user["role"])
        return {"user": user}

    @app.get("/api/auth/me")
    def me(request: Request) -> dict[str, Any]:
        cfg = auth.load_config(settings)
        user = auth.user_from_token(settings, request.cookies.get(auth.COOKIE))
        if cfg.enabled and user is None:
            raise HTTPException(status_code=401, detail="Not signed in")
        return {"enabled": cfg.enabled, "user": user}

    @app.post("/api/auth/logout")
    def sign_out(request: Request, response: Response) -> dict[str, str]:
        user = auth.user_from_token(settings, request.cookies.get(auth.COOKIE))
        response.delete_cookie(auth.COOKIE, path="/")
        if user:
            activity.record(settings, "sign_out", user["name"], f"{user['name']} signed out")
        return {"status": "signed_out"}

    @app.get("/api/portfolio")
    def portfolio() -> list[dict[str, Any]]:
        return domain_ops.portfolio(settings)

    @app.post("/api/domains/preview")
    def domain_preview(req: DomainCreate) -> dict[str, Any]:
        return domain_ops.preview(settings, req.spec)

    @app.post("/api/domains")
    def create_domain(req: DomainCreate) -> dict[str, Any]:
        try:
            return domain_ops.create(settings, req.spec, auth.actor_name())
        except domain_ops.DomainError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.put("/api/domains/{domain}")
    def update_domain(domain: str, req: DomainUpdate) -> dict[str, Any]:
        try:
            return domain_ops.update(settings, domain, req.model_dump(), auth.actor_name())
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except domain_ops.DomainError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.delete("/api/domains/{domain}")
    def delete_domain(domain: str) -> dict[str, Any]:
        try:
            return domain_ops.delete(settings, domain, auth.actor_name())
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except domain_ops.DomainError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/activity")
    def activity_feed(limit: int = 100, kind: str | None = None) -> list[dict[str, Any]]:
        return activity.feed(settings, max(1, min(limit, 500)), kind)

    @app.get("/api/engines")
    def engines() -> list[dict[str, Any]]:
        return catalog.engine_options(settings)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return catalog.health(settings)

    @app.get("/api/domains")
    def domains() -> list[dict[str, Any]]:
        return catalog.list_domains(settings)

    @app.get("/api/domains/{domain}")
    def domain(domain: str) -> dict[str, Any]:
        try:
            return catalog.domain_overview(settings, domain)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    @app.get("/api/domains/{domain}/page")
    def domain_page(domain: str) -> dict[str, Any]:
        try:
            return navigation.domain_page(settings, domain)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    @app.get("/api/domains/{domain}/sidebar")
    def domain_sidebar(domain: str) -> dict[str, Any]:
        try:
            return navigation.sidebar(settings, domain)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    @app.get("/api/freshness/standards")
    def freshness_standards() -> dict[str, Any]:
        return freshness.standards(settings)

    @app.get("/api/domains/{domain}/register")
    def table_register(domain: str) -> dict[str, Any]:
        try:
            return register.register(settings, domain)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    @app.get("/api/domains/{domain}/register/export")
    def table_register_export(domain: str, format: Literal["csv", "json"] = "csv") -> Response:
        try:
            text = register.export(settings, domain, format)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        return Response(text, media_type="text/csv" if format == "csv" else "application/json",
                        headers={"Content-Disposition": f'attachment; filename="{domain}-register.{format}"'})

    @app.get("/api/domains/{domain}/day-check")
    def day_check_view(domain: str, date: date | None = None) -> dict[str, Any]:
        try:
            return day_check.view(settings, domain, date)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    @app.post("/api/domains/{domain}/day-check")
    def day_check_run(domain: str, body: DayCheckRequest) -> dict[str, Any]:
        try:
            return day_check.check(settings, domain, body.business_date, body.tables, body.engine)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/domains/{domain}/day-check/export")
    def day_check_export(domain: str, format: Literal["csv", "json"] = "csv", date: date | None = None) -> Response:
        try:
            text = day_check.export(settings, domain, format, date)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        return Response(text, media_type="text/csv" if format == "csv" else "application/json",
                        headers={"Content-Disposition": f'attachment; filename="{domain}-day-check.{format}"'})

    def _lineage(call: Any, *args: Any) -> Any:
        try:
            return call(settings, *args)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    @app.get("/api/domains/{domain}/lineage")
    def domain_lineage(domain: str) -> dict[str, Any]:
        return _lineage(lineage.overview, domain)

    @app.get("/api/domains/{domain}/lineage/table")
    def table_lineage(domain: str, table: str) -> dict[str, Any]:
        return _lineage(lineage.table_view, domain, table)

    @app.get("/api/domains/{domain}/lineage/column")
    def column_lineage(domain: str, table: str, column: str) -> dict[str, Any]:
        return _lineage(lineage.column_view, domain, table, column)

    @app.get("/api/domains/{domain}/lineage/export")
    def lineage_export(domain: str, format: Literal["csv", "json"] = "csv") -> Response:
        return Response(_lineage(lineage.export, domain, format),
                        media_type="text/csv" if format == "csv" else "application/json",
                        headers={"Content-Disposition": f'attachment; filename="{domain}-lineage.{format}"'})

    # Business glossary (D195) ------------------------------------------------------------------------
    def _glossary(call: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return call(settings, *args, **kwargs)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except glossary.GlossaryError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    def _signed_in() -> str | None:
        return (auth.current_user.get() or {}).get("name")

    @app.get("/api/domains/{domain}/glossary")
    def domain_glossary(domain: str) -> dict[str, Any]:
        return _glossary(glossary.overview, domain)

    @app.get("/api/domains/{domain}/glossary/table")
    def glossary_table(domain: str, table: str) -> dict[str, Any]:
        return _glossary(glossary.table_view, domain, table)

    @app.put("/api/domains/{domain}/glossary/column")
    def glossary_column_save(domain: str, req: GlossaryColumnSave) -> dict[str, Any]:
        return _glossary(glossary.save_column, domain, req.table, req.column, req.changes, _signed_in())

    @app.put("/api/domains/{domain}/glossary/table")
    def glossary_table_save(domain: str, req: GlossaryTableSave) -> dict[str, Any]:
        return _glossary(glossary.save_table, domain, req.table, req.values)

    @app.post("/api/domains/{domain}/glossary/draft")
    def glossary_draft(domain: str, req: GlossaryTableAsk) -> dict[str, Any]:
        return _glossary(glossary_agent.draft, domain, req.table)

    @app.post("/api/domains/{domain}/glossary/accept")
    def glossary_accept(domain: str, req: GlossaryTableAsk) -> dict[str, Any]:
        return _glossary(glossary.accept, domain, req.table, req.columns, _signed_in(), still_right=req.still_right)

    @app.post("/api/domains/{domain}/glossary/check-name")
    def glossary_check_name(domain: str, req: GlossaryNameCheck) -> dict[str, Any]:
        return _glossary(glossary.check_name, domain, req.name, req.term)

    @app.put("/api/domains/{domain}/glossary/term")
    def glossary_term_save(domain: str, req: GlossaryTermSave) -> dict[str, Any]:
        return _glossary(glossary.save_term, domain, req.values, req.term, _signed_in())

    @app.delete("/api/domains/{domain}/glossary/term")
    def glossary_term_delete(domain: str, term: str) -> dict[str, Any]:
        return _glossary(glossary.delete_term, domain, term)

    # Knowledge notes (D221) --------------------------------------------------------------------------
    def _knowledge(call: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return call(settings, *args, **kwargs)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except knowledge.KnowledgeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/knowledge")
    def knowledge_overview() -> dict[str, Any]:
        return _knowledge(knowledge.overview)

    @app.get("/api/knowledge/note")
    def knowledge_note(id: str) -> dict[str, Any]:
        return _knowledge(knowledge.view, id)

    @app.put("/api/knowledge/note")
    def knowledge_note_save(req: KnowledgeNoteSave) -> dict[str, Any]:
        return _knowledge(knowledge.save_draft, req.values, req.id, _signed_in())

    @app.post("/api/knowledge/approve")
    def knowledge_approve(req: KnowledgeNoteAsk) -> dict[str, Any]:
        return _knowledge(knowledge.approve, req.id, _signed_in(), req.seen)

    @app.post("/api/knowledge/retire")
    def knowledge_retire(req: KnowledgeNoteAsk) -> dict[str, Any]:
        return _knowledge(knowledge.retire, req.id, req.reason, _signed_in())

    @app.delete("/api/knowledge/draft")
    def knowledge_draft_discard(id: str) -> dict[str, Any]:
        return _knowledge(knowledge.discard, id)

    @app.get("/api/knowledge/search")
    def knowledge_search(q: str = "", system: str | None = None, object: str | None = None,
                         column: list[str] = Query(default=[]), every_state: bool = False, limit: int = 5
                         ) -> list[dict[str, Any]]:
        return _knowledge(knowledge.search, q, systems=[system] if system else [], objects=[object] if object else [],
                          columns=column, every_state=every_state, limit=limit)

    @app.post("/api/knowledge/starter")
    def knowledge_starter(req: KnowledgeStarter) -> dict[str, Any]:
        return _knowledge(knowledge.add_starter, req.area)

    @app.get("/api/domains/{domain}/glossary/export")
    def glossary_export(domain: str, table: str | None = None) -> Response:
        return Response(_glossary(glossary_sheet.export, domain, [table] if table else None),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{domain}-glossary.xlsx"'})

    @app.get("/api/domains/{domain}/systems/{system}")
    def source_system(domain: str, system: str) -> dict[str, Any]:
        try:
            return navigation.source_system_page(settings, domain, system)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    @app.post("/api/domains/{domain}/systems/{system}/rename")
    def rename_system(domain: str, system: str, req: RenameRequest) -> dict[str, Any]:
        return lifecycle_call(system_renames.rename_system, domain, system, req.new_name)

    @app.delete("/api/domains/{domain}/systems/{system}")
    def delete_system(domain: str, system: str) -> dict[str, Any]:
        return lifecycle_call(system_renames.delete_system, domain, system)

    @app.get("/api/search")
    def search(q: str = "", limit: int = navigation.SEARCH_LIMIT) -> list[dict[str, Any]]:
        return navigation.search(settings, q, max(1, min(limit, 100)))

    # Database sources (D49) ------------------------------------------------------------------------

    def source_call(fn, *args, request: Request | None = None, **kwargs) -> dict[str, Any]:
        if request is not None and not settings_store.is_local_client(request.client.host if request.client else None):
            raise HTTPException(status_code=403, detail="Connections can only be changed from this machine")
        try:
            return fn(settings, *args, **kwargs)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except (jdbc_source.SourceError, LifecycleError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Source types (D53) --------------------------------------------------------------------------
    def source_type_call(fn, *args, **kwargs):
        try:
            return fn(settings, *args, **kwargs)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except (source_types.SourceTypeError, LifecycleError, onboard.SampleError,
                system_methods.MethodError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/source-types")
    def list_source_types() -> list[dict[str, Any]]:
        return source_types.source_types()

    @app.post("/api/domains/{domain}/source-systems")
    def add_source_system(domain: str, req: SourceSystemCreate) -> dict[str, Any]:
        return source_type_call(source_types.add_system, domain, req.name, req.connector, req.cdc_tool,
                                req.description)

    @app.post("/api/domains/{domain}/source-systems/{system}/methods")
    def add_system_method(domain: str, system: str, req: SystemMethodCreate) -> dict[str, Any]:
        """Add an ingestion method (files, JDBC, CDC, ...) to a source system, with default settings (D104)."""
        return source_type_call(system_methods.add_method, domain, system, req.connector, req.cdc_tool)

    @app.post("/api/onboard/connector")
    def onboard_connector(req: ConnectorOnboard) -> dict[str, Any]:
        return source_type_call(source_types.draft_object, req.domain, req.system, req.object, req.source,
                                columns=req.columns, key=req.key, sample_id=req.sample_id)

    @app.post("/api/domains/{domain}/systems")
    def add_system(request: Request, domain: str, req: SystemCreate) -> dict[str, Any]:
        return source_call(jdbc_source.add_system, domain, req.name, req.description, req.url, req.use_sample,
                           details=req.details, request=request)

    @app.get("/api/connectors/database-types")
    def database_types() -> list[dict[str, Any]]:
        return jdbc_source.database_types()

    @app.post("/api/connectors/test")
    def test_new_connection(request: Request, req: ConnectionTest) -> dict[str, Any]:
        return source_call(jdbc_source.test_new_connection, req.url, req.details, request=request)

    @app.get("/api/domains/{domain}/systems/{system}/connection")
    def connection(domain: str, system: str) -> dict[str, Any]:
        return source_call(jdbc_source.connection_view, domain, system)

    @app.put("/api/domains/{domain}/systems/{system}/connection")
    def save_connection(request: Request, domain: str, system: str, req: ConnectionSave) -> dict[str, Any]:
        return source_call(jdbc_source.save_connection, domain, system, req.url, req.details, request=request)

    @app.post("/api/domains/{domain}/systems/{system}/connection/sample")
    def use_sample_db(request: Request, domain: str, system: str) -> dict[str, Any]:
        return source_call(jdbc_source.use_sample, domain, system, request=request)

    @app.post("/api/domains/{domain}/systems/{system}/connection/test")
    def test_connection(domain: str, system: str, req: ConnectionTest) -> dict[str, Any]:
        return source_call(jdbc_source.test_connection, domain, system, req.url, req.details)

    @app.post("/api/domains/{domain}/systems/{system}/connection/sample-changes")
    def sample_changes(request: Request, domain: str, system: str) -> dict[str, Any]:
        return source_call(jdbc_source.sample_changes, domain, system, request=request)

    @app.get("/api/domains/{domain}/systems/{system}/tables")
    def list_tables(domain: str, system: str) -> dict[str, Any]:
        return source_call(jdbc_source.list_tables, domain, system)

    @app.post("/api/domains/{domain}/systems/{system}/import")
    def import_tables(domain: str, system: str, req: TableImport) -> dict[str, Any]:
        tables = [{"schema": t.schema_, "table": t.table} for t in req.tables]
        return source_call(jdbc_source.import_tables, domain, system, tables, publish=req.publish or req.run,
                           run=req.run)

    # Salesforce sources (D110) ---------------------------------------------------------------------

    def salesforce_call(fn, *args, request: Request | None = None, **kwargs) -> dict[str, Any]:
        if request is not None and not settings_store.is_local_client(request.client.host if request.client else None):
            raise HTTPException(status_code=403, detail="Connections can only be changed from this machine")
        try:
            return fn(settings, *args, **kwargs)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except (salesforce_source.SalesforceSourceError, LifecycleError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    sf = "/api/domains/{domain}/systems/{system}/salesforce"

    def _method_call(settings_, fn, *args):
        try:
            return fn(settings_, *args)
        except system_methods.MethodError as exc:
            raise salesforce_source.SalesforceSourceError(str(exc)) from exc

    @app.get(f"{sf}/connection")
    def salesforce_connection(domain: str, system: str, connection: str | None = None) -> dict[str, Any]:
        return salesforce_call(salesforce_source.connection_view, domain, system, connection=connection)

    @app.put(f"{sf}/connection")
    def save_salesforce_connection(request: Request, domain: str, system: str,
                                   req: SalesforceConnection, connection: str | None = None) -> dict[str, Any]:
        return salesforce_call(salesforce_source.save_connection, domain, system, req.details, request=request,
                               connection=connection)

    @app.post(f"{sf}/connection/demo")
    def use_salesforce_demo(request: Request, domain: str, system: str, connection: str | None = None) -> dict[str, Any]:
        return salesforce_call(salesforce_source.use_demo_org, domain, system, request=request, connection=connection)

    @app.post(f"{sf}/connection/test")
    def test_salesforce_connection(domain: str, system: str, req: SalesforceConnection,
                                   connection: str | None = None) -> dict[str, Any]:
        return salesforce_call(salesforce_source.test_connection, domain, system, req.details, connection=connection)

    @app.get(f"{sf}/objects")
    def salesforce_objects(domain: str, system: str, connection: str | None = None) -> dict[str, Any]:
        return salesforce_call(salesforce_source.list_objects, domain, system, connection=connection)

    @app.get(f"{sf}/objects/{{sobject}}")
    def salesforce_object(domain: str, system: str, sobject: str, connection: str | None = None) -> dict[str, Any]:
        return salesforce_call(salesforce_source.describe_object, domain, system, sobject, connection=connection)

    @app.post(f"{sf}/import")
    def import_salesforce_objects(domain: str, system: str, req: SalesforceImport,
                                  connection: str | None = None) -> dict[str, Any]:
        return salesforce_call(salesforce_source.import_objects, domain, system,
                               [o.model_dump() for o in req.objects], publish=req.publish, connection=connection)

    # Named connections (D124): a second org inside the same business system.

    @app.get(f"{sf}/connections")
    def salesforce_connections(domain: str, system: str) -> list[dict[str, Any]]:
        return salesforce_call(salesforce_source.connections, domain, system)

    @app.post(f"{sf}/connections")
    def add_salesforce_connection(request: Request, domain: str, system: str,
                                  req: SalesforceNamedConnection) -> dict[str, Any]:
        return salesforce_call(_method_call, system_methods.add_connection, domain, system, req.name,
                               req.description, request=request)

    @app.delete(f"{sf}/connections/{{name}}")
    def remove_salesforce_connection(request: Request, domain: str, system: str, name: str) -> dict[str, Any]:
        return salesforce_call(_method_call, system_methods.remove_connection, domain, system, name, request=request)

    # REST API sources (D177) ---------------------------------------------------------------------------------------

    def rest_call(fn, *args, request: Request | None = None, **kwargs) -> dict[str, Any]:
        if request is not None and not settings_store.is_local_client(request.client.host if request.client else None):
            raise HTTPException(status_code=403, detail="Connections can only be changed from this machine")
        try:
            return fn(settings, *args, **kwargs)
        except catalog.NotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (rest_source.RestSourceError, onboard.SampleError, LifecycleError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    rest = "/api/domains/{domain}/systems/{system}/rest"

    @app.get(rest + "/connection")
    def rest_connection(domain: str, system: str) -> dict[str, Any]:
        return rest_call(rest_source.connection_view, domain, system)

    @app.put(rest + "/connection")
    def save_rest_connection(request: Request, domain: str, system: str, req: RestConnection) -> dict[str, Any]:
        return rest_call(rest_source.save_connection, domain, system, req.details, req.requests_per_minute,
                         request=request)

    @app.post(rest + "/connection/demo")
    def use_rest_demo(request: Request, domain: str, system: str) -> dict[str, Any]:
        return rest_call(rest_source.use_demo, domain, system, request=request)

    @app.post(rest + "/connection/test")
    def test_rest_connection(request: Request, domain: str, system: str, req: RestConnection) -> dict[str, Any]:
        return rest_call(rest_source.test_connection, domain, system, req.details, req.path, request=request)

    @app.post(rest + "/curl")
    def read_rest_curl(request: Request, domain: str, system: str, req: RestCurl) -> dict[str, Any]:
        """Read a pasted curl command as text. It is never run."""
        return rest_call(rest_source.from_curl, domain, system, req.text, request=request)

    @app.post(rest + "/sample")
    def read_rest_sample(domain: str, system: str, req: RestSample) -> dict[str, Any]:
        return rest_call(rest_source.from_sample, domain, system, req.texts, req.source)

    @app.post(rest + "/try")
    def try_rest_source(request: Request, domain: str, system: str, req: RestTry) -> dict[str, Any]:
        return rest_call(rest_source.try_it, domain, system, req.source, req.key, req.sample_id,
                         request=request)

    @app.post(rest + "/draft")
    def draft_rest_object(domain: str, system: str, req: RestDraft) -> dict[str, Any]:
        return rest_call(rest_source.draft_object, domain, system, req.object, req.source, req.sample_id, key=req.key,
                         use_ai=req.use_ai, lists=req.lists)

    @app.post(rest + "/lists")
    def choose_rest_lists(domain: str, system: str, req: RestLists) -> dict[str, Any]:
        """What each list in the sample becomes, with the person's choices (D179). No call is made."""
        return rest_call(rest_source.choose_lists, domain, system, req.sample_id, req.lists, req.key, req.time_zone)

    # Sign in with Salesforce (D111): the org's login window comes back to one fixed callback URL, which must be
    # listed on the external client app, so the callback is not under a domain or system.

    def _base_url(request: Request) -> str:
        return str(request.base_url).rstrip("/")

    @app.get(f"{sf}/sign-in")
    def salesforce_sign_in_setup(request: Request, domain: str, system: str,
                                 connection: str | None = None) -> dict[str, Any]:
        return salesforce_call(salesforce_source.sign_in_setup, domain, system, _base_url(request),
                               connection=connection)

    @app.post(f"{sf}/sign-in")
    def start_salesforce_sign_in(request: Request, domain: str, system: str, req: SalesforceSignIn,
                                 connection: str | None = None) -> dict[str, Any]:
        return salesforce_call(salesforce_source.start_sign_in, domain, system, req.instance_url, _base_url(request),
                               req.client_id, req.client_secret, request=request, connection=connection)

    @app.get("/api/salesforce/oauth/status/{state}")
    def salesforce_sign_in_status(state: str) -> dict[str, Any]:
        return salesforce_source.sign_in_status(state)

    @app.get(salesforce_source.CALLBACK_PATH, response_class=HTMLResponse)
    def salesforce_oauth_callback(request: Request, state: str = "", code: str = "", error: str = "",
                                  error_description: str = "") -> HTMLResponse:
        if not settings_store.is_local_client(request.client.host if request.client else None):
            raise HTTPException(status_code=403, detail="Connections can only be changed from this machine")
        result = salesforce_source.finish_sign_in(settings, state, code, error, error_description)
        return HTMLResponse(sign_in_page(result), headers=PAGE_HEADERS)

    @app.get(salesforce_source.DEMO_LOGIN_PATH, response_class=HTMLResponse)
    def salesforce_demo_login(request: Request) -> HTMLResponse:
        if not settings_store.is_local_client(request.client.host if request.client else None):
            raise HTTPException(status_code=403, detail="Connections can only be changed from this machine")
        query = dict(request.query_params)
        try:
            allow = salesforce_source.demo_authorize(query)
        except salesforce_source.SalesforceSourceError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return HTMLResponse(demo_login_page(allow), headers=PAGE_HEADERS)

    def settings_call(request: Request, fn, *args, write: bool = True) -> dict[str, Any]:
        if write and not settings_store.is_local_client(request.client.host if request.client else None):
            raise HTTPException(status_code=403, detail="Settings can only be changed from this machine")
        try:
            return fn(settings, *args)
        except settings_store.SettingsLocked as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except settings_store.SettingsError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/settings/llm")
    def llm_settings() -> dict[str, Any]:
        return settings_store.llm_view(settings)

    @app.put("/api/settings/llm")
    def save_llm_settings(request: Request, req: LLMSettingsSave) -> dict[str, Any]:
        return settings_call(request, settings_store.save_llm, req.values)

    @app.delete("/api/settings/llm/{field}")
    def reset_llm_setting(request: Request, field: str) -> dict[str, Any]:
        return settings_call(request, settings_store.reset_field, field)

    @app.put("/api/settings/llm/api-key")
    def save_api_key(request: Request, req: ApiKeySave) -> dict[str, Any]:
        return settings_call(request, settings_store.set_api_key, req.api_key)

    @app.get("/api/settings/llm/status")
    def llm_status() -> dict[str, Any]:
        return settings_store.connection_status(settings)

    @app.post("/api/settings/llm/test")
    def test_llm(request: Request, req: LLMTest) -> dict[str, Any]:
        return settings_call(request, settings_store.run_connection_test, req.values)

    @app.get("/api/settings/llm/aws-profiles")
    def aws_profile_list() -> dict[str, Any]:
        return {"profiles": aws_profiles.list_profiles(), "aws_cli": aws_profiles.aws_cli() is not None,
                "install_url": aws_profiles.AWS_CLI_INSTALL}

    @app.post("/api/settings/llm/sso-login")
    def sso_login(request: Request, req: SsoLogin) -> dict[str, Any]:
        if not settings_store.is_local_client(request.client.host if request.client else None):
            raise HTTPException(status_code=403, detail="SSO sign-in can only start from this machine")
        if aws_profiles.get_profile(req.profile) is None:
            raise HTTPException(status_code=404, detail=f"AWS profile {req.profile!r} not found")
        return aws_profiles.start_sso_login(req.profile)

    @app.get("/api/settings/llm/sso-login/{job_id}")
    def sso_login_job(job_id: str) -> dict[str, Any]:
        try:
            return aws_profiles.sso_login_job(job_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # Domain repositories (D86) ---------------------------------------------------------------------------
    @app.get("/api/settings/standards")
    def standards() -> dict[str, Any]:
        return settings_store.standards_view(settings)

    @app.put("/api/settings/standards")
    def standards_save(request: Request, req: LLMSettingsSave) -> dict[str, Any]:
        return settings_call(request, settings_store.save_standards, req.values)

    @app.get("/api/settings/domain-repos")
    def domain_repo_settings() -> dict[str, Any]:
        return domain_repos.view(settings)

    @app.put("/api/settings/domain-repos/token")
    def save_github_token(request: Request, req: TokenSave) -> dict[str, Any]:
        return settings_call(request, domain_repos.set_token, req.token)

    @app.post("/api/settings/domain-repos/test")
    def test_domain_repo(request: Request, req: DomainRepoTest) -> dict[str, Any]:
        return settings_call(request, domain_repos.test_connection, req.values, write=False)

    # LUMEN releases (D186)
    @app.get("/api/settings/lumen-releases")
    def lumen_release_list() -> dict[str, Any]:
        return lumen_releases.view(settings)

    @app.put("/api/settings/lumen-releases")
    def save_lumen_location(request: Request, req: LLMSettingsSave) -> dict[str, Any]:
        return settings_call(request, lumen_releases.save_location, req.values)

    @app.post("/api/settings/lumen-releases/look")
    def look_for_lumen_releases(request: Request) -> dict[str, Any]:
        return settings_call(request, lumen_releases.look_now)

    def publish_call(fn, *args, **kwargs) -> dict[str, Any]:
        try:
            return fn(settings, *args, **kwargs)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except domain_publish.PublishError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/objects/{domain}/{name}/domain-repo/preview")
    def domain_repo_preview(domain: str, name: str, adapter: str | None = None, link: str | None = None
                            ) -> dict[str, Any]:
        return publish_call(domain_publish.preview, domain, name, adapter, link)

    @app.post("/api/objects/{domain}/{name}/domain-repo/publish")
    def domain_repo_publish(domain: str, name: str, req: DomainPublish) -> dict[str, Any]:
        return publish_call(domain_publish.open_pull_request, domain, name, req.adapter, req.link)

    @app.post("/api/objects/{domain}/{name}/domain-repo/initialize")
    def domain_repo_initialize(domain: str, name: str, req: DomainPublish) -> dict[str, Any]:
        return publish_call(domain_publish.initialize_repo, domain, name, req.link)

    @app.get("/api/objects/{domain}/{name}/domain-repo/status")
    def domain_repo_status(domain: str, name: str) -> dict[str, Any]:
        return publish_call(domain_publish.status, domain, name)

    def pin_call(fn, *args) -> dict[str, Any]:
        try:
            return fn(settings, *args)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except lumen_pins.PinError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/objects/{domain}/{name}/lumen-pin")
    def object_lumen_pin(domain: str, name: str) -> dict[str, Any]:
        return pin_call(lumen_pins.object_pin, domain, name)

    @app.put("/api/objects/{domain}/{name}/lumen-pin")
    def save_object_lumen_pin(domain: str, name: str, req: LumenPinSave) -> dict[str, Any]:
        return pin_call(lumen_pins.set_object_pin, domain, name, req.version)

    def start_call(fn, *args) -> dict[str, Any]:
        try:
            return fn(settings, *args)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except job_start.StartError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/objects/{domain}/{name}/job-start")
    def object_job_start(domain: str, name: str) -> dict[str, Any]:
        return start_call(job_start.describe, domain, name)

    @app.put("/api/objects/{domain}/{name}/job-start")
    def save_object_job_start(domain: str, name: str, req: JobStartSave) -> dict[str, Any]:
        return start_call(job_start.save, domain, name, req.model_dump(exclude_unset=True))

    @app.get("/api/domains/{domain}/run-groups/{group}/lumen-pin")
    def group_lumen_pin(domain: str, group: str) -> dict[str, Any]:
        return pin_call(lumen_pins.group_pin, domain, group)

    @app.put("/api/domains/{domain}/run-groups/{group}/lumen-pin")
    def save_group_lumen_pin(domain: str, group: str, req: LumenPinSave) -> dict[str, Any]:
        return pin_call(lumen_pins.set_group_pin, domain, group, req.version)

    # Model publish (D129): the same pull request flow, with a runner picked at publish
    @app.get("/api/domains/{domain}/models/{model}/domain-repo/preview")
    def model_repo_preview(domain: str, model: str, adapter: str | None = None, link: str | None = None
                           ) -> dict[str, Any]:
        return publish_call(domain_publish.model_preview, domain, model, adapter, link)

    @app.post("/api/domains/{domain}/models/{model}/domain-repo/publish")
    def model_repo_publish(domain: str, model: str, req: DomainPublish) -> dict[str, Any]:
        return publish_call(domain_publish.open_model_pull_request, domain, model, req.adapter, req.link)

    @app.post("/api/domains/{domain}/models/{model}/domain-repo/initialize")
    def model_repo_initialize(domain: str, model: str, req: DomainPublish) -> dict[str, Any]:
        return publish_call(domain_publish.initialize_model_repo, domain, model, req.link)

    @app.get("/api/domains/{domain}/models/{model}/domain-repo/status")
    def model_repo_status(domain: str, model: str) -> dict[str, Any]:
        return publish_call(domain_publish.model_status, domain, model)

    @app.get("/api/domains/{domain}/models/{model}/lumen-pin")
    def model_lumen_pin(domain: str, model: str) -> dict[str, Any]:
        return pin_call(lumen_pins.model_pin, domain, model)

    @app.put("/api/domains/{domain}/models/{model}/lumen-pin")
    def save_model_lumen_pin(domain: str, model: str, req: LumenPinSave) -> dict[str, Any]:
        return pin_call(lumen_pins.set_model_pin, domain, model, req.version)

    @app.get("/api/objects/{domain}/{name}")
    def object_detail(domain: str, name: str) -> dict[str, Any]:
        try:
            return catalog.object_detail(settings, domain, name)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    @app.get("/api/objects/{domain}/{name}/runs")
    def runs(domain: str, name: str) -> list[dict[str, Any]]:
        return catalog.runs_with_groups(settings, obj(domain, name))

    def loaded(spec: Any, load: Callable[[Any], list[dict[str, Any]]]) -> dict[str, Any]:
        try:
            results = load(spec)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except catalog.EngineUnavailable as exc:  # Spark without Java, for example: nothing was landed or run
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (ValueError, NotImplementedError) as exc:  # bad file name, connection problem, unsupported pattern
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - show the reason in the UI instead of a bare 500
            raise HTTPException(status_code=500, detail=f"Run failed: {type(exc).__name__}: {exc}") from exc
        return {"results": results, "summary": catalog.object_summary(settings, spec)}

    @app.post("/api/objects/{domain}/{name}/runs")
    def run_now(domain: str, name: str, req: RunRequest) -> dict[str, Any]:
        return loaded(obj(domain, name), lambda spec: catalog.run_object(
            settings, spec, sample=req.sample, force=req.force, business_date=req.business_date, engine=req.engine,
            log_id=req.log_id, to=req.to))

    @app.get("/api/objects/{domain}/{name}/waiting")
    def waiting_batches(domain: str, name: str, engine: str | None = None) -> dict[str, Any]:
        """The rows that wait in staging, and whether a load of this object can stop there (D212)."""
        return catalog.waiting_batches(settings, obj(domain, name), engine)

    @app.post("/api/objects/{domain}/{name}/waiting/load")
    def load_waiting(domain: str, name: str, req: LoadWaitingRequest) -> dict[str, Any]:
        return loaded(obj(domain, name), lambda spec: catalog.load_waiting(settings, spec, engine=req.engine, log_id=req.log_id))

    @app.get("/api/objects/{domain}/{name}/schema-events")
    def schema_events(domain: str, name: str) -> list[dict[str, Any]]:
        return catalog.schema_events_for(settings, obj(domain, name))

    @app.get("/api/objects/{domain}/{name}/schema-events/{batch_id}/draft")
    def schema_event_draft(domain: str, name: str, batch_id: str) -> dict[str, Any]:
        spec = obj(domain, name)
        event = next((e for e in catalog.schema_events_for(settings, spec) if e.get("batch_id") == batch_id), None)
        if event is None:
            raise HTTPException(status_code=404, detail=f"schema event {batch_id!r} not found")
        return {"spec": catalog.draft_from_schema_event(settings, spec, event), "event": event}

    @app.post("/api/objects/{domain}/{name}/schema-events/{batch_id}/load-with-blanks")
    def schema_event_load_with_blanks(domain: str, name: str, batch_id: str) -> dict[str, Any]:
        obj(domain, name)
        try:
            return catalog.load_with_blanks(settings, domain, name, batch_id)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except (LifecycleError, catalog.EngineUnavailable) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/objects/{domain}/{name}/schema-events/{batch_id}/dismiss")
    def schema_event_dismiss(domain: str, name: str, batch_id: str) -> dict[str, Any]:
        obj(domain, name)
        try:
            return catalog.dismiss_schema_event(settings, domain, name, batch_id)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except LifecycleError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/objects/{domain}/{name}/data")
    def data(domain: str, name: str, layer: str = "base", limit: int = catalog.PREVIEW_LIMIT,
             engine: str | None = None) -> dict[str, Any]:
        try:
            return catalog.preview(settings, catalog.load_table_spec(settings, domain, name), layer, limit, engine=engine)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/objects/{domain}/{name}/row-counts")
    def row_counts(domain: str, name: str, layer: str = "datalake", engine: str | None = None) -> dict[str, Any]:
        try:
            return {"rows": catalog.row_counts(settings, catalog.load_object(settings, domain, name), layer, engine)}
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/domains/{domain}/table-format/{kind}/{name}")
    def about_table_format(domain: str, kind: Literal["object", "model"], name: str) -> dict[str, Any]:
        return table_format.about(settings, domain, kind, name)

    @app.get("/api/objects/{domain}/{name}/changes")
    def changes(domain: str, name: str, engine: str | None = None) -> dict[str, Any]:
        try:
            return change_list.recent(settings, catalog.load_object(settings, domain, name), engine)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/objects/{domain}/{name}/runs/{batch_id}/log")
    def run_log_saved(domain: str, name: str, batch_id: str) -> dict[str, Any]:
        try:
            return catalog.run_log_for(settings, obj(domain, name), batch_id)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    @app.get("/api/run-logs/{log_id}")
    def run_log_live(log_id: str, after: int = 0) -> dict[str, Any]:
        from prism.core import run_log

        return run_log.live(log_id, max(0, after))

    @app.get("/api/objects/{domain}/{name}/run-control")
    def run_control(domain: str, name: str) -> list[dict[str, Any]]:
        return catalog.run_control_for(settings, obj(domain, name))

    def lifecycle_call(fn, *args, **kwargs) -> dict[str, Any]:
        try:
            return fn(settings, *args, **kwargs)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except LifecycleError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/objects/{domain}/{name}/drafts")
    def start_draft(domain: str, name: str, req: DraftStart) -> dict[str, Any]:
        draft = lifecycle_call(catalog.start_draft, domain, name, req.source_event)
        return lifecycle_call(catalog.get_draft, draft["id"])

    @app.get("/api/drafts/{draft_id}")
    def get_draft(draft_id: str) -> dict[str, Any]:
        return lifecycle_call(catalog.get_draft, draft_id)

    @app.put("/api/drafts/{draft_id}")
    def save_draft(draft_id: str, req: DraftSave) -> dict[str, Any]:
        return lifecycle_call(catalog.save_draft, draft_id, req.spec)

    @app.post("/api/drafts/{draft_id}/approve")
    def approve_draft(draft_id: str, req: DraftApprove) -> dict[str, Any]:
        return lifecycle_call(catalog.approve_draft, draft_id, req.confirm_breaking, req.checked,
                              req.confirm_unseen)

    @app.post("/api/drafts/{draft_id}/publish")
    def publish_draft(draft_id: str) -> dict[str, Any]:
        return lifecycle_call(catalog.publish_draft, draft_id)

    @app.delete("/api/drafts/{draft_id}")
    def discard_draft(draft_id: str) -> dict[str, Any]:
        return lifecycle_call(catalog.discard_draft, draft_id)

    @app.post("/api/objects/{domain}/{name}/rename")
    def rename_object(domain: str, name: str, req: RenameRequest) -> dict[str, Any]:
        return lifecycle_call(catalog.rename_object, domain, name, req.new_name)

    @app.delete("/api/objects/{domain}/{name}")
    def delete_object(domain: str, name: str) -> dict[str, Any]:
        return lifecycle_call(catalog.delete_object, domain, name)

    @app.get("/api/objects/{domain}/{name}/run-options")
    def run_options(domain: str, name: str) -> list[dict[str, Any]]:
        return catalog.run_options(settings, obj(domain, name))

    @app.post("/api/samples/upload")
    async def upload_sample(request: Request, filename: str, partial: bool = False) -> dict[str, Any]:
        try:
            return onboard.save_sample(settings, filename, await request.body(), partial=partial)
        except onboard.SampleError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/samples/synthetic")
    def synthetic_samples() -> list[dict[str, str]]:
        return [{"name": k, "description": v} for k, v in onboard.SYNTHETIC_SAMPLES.items()]

    @app.post("/api/samples/synthetic/{name}")
    def synthetic_sample(name: str) -> dict[str, Any]:
        try:
            return onboard.synthetic_sample(settings, name)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/samples/{sample_id}/profile")
    def profile(sample_id: str, records_path: str | None = None, kind: str | None = None) -> dict[str, Any]:
        try:
            return catalog.profile_sample(settings, sample_id, records_path, kind)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except onboard.SampleError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/samples/{sample_id}/json-profile")
    def json_profile(sample_id: str, req: JsonProfileRequest) -> dict[str, Any]:
        """Read a JSON sample again with a person's choices (D178)."""
        try:
            return catalog.profile_sample(settings, sample_id, req.records_path, req.kind, req.lists)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except onboard.SampleError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/drafts/{draft_id}/json-lists")
    def json_lists(draft_id: str, records_path: str | None = None, kind: str | None = None) -> dict[str, Any]:
        return lifecycle_call(catalog.json_lists, draft_id, records_path, kind)

    @app.get("/api/onboard/suggest")
    def onboard_suggest(domain: str, system: str, sample_id: str) -> dict[str, Any]:
        return lifecycle_call(catalog.onboard_suggestions, domain, sample_id, system)

    @app.post("/api/onboard")
    def onboard_start(req: OnboardRequest) -> dict[str, Any]:
        try:
            draft = lifecycle_call(catalog.onboard_draft, req.domain, req.system, req.object, req.sample_id,
                                   use_ai=req.use_ai, records_path=req.records_path, kind=req.kind, lists=req.lists)
        except onboard.SampleError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return lifecycle_call(catalog.get_draft, draft["id"])

    @app.get("/api/ai/status")
    def ai_status() -> dict[str, Any]:
        return catalog.ai_status(settings)

    # Assistant (D100): read-only chat; a proposal becomes a draft only when the person saves it.
    @app.get("/api/assistant/suggestions")
    def assistant_suggestions(page: str | None = None) -> dict[str, Any]:
        return {"prompts": assistant.suggestions_for({"page": page} if page else None)}

    @app.post("/api/assistant/chat")
    def assistant_chat(req: AssistantChat) -> dict[str, Any]:
        try:
            return assistant.chat(settings, req.messages, req.context)
        except assistant.AssistantError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/assistant/proposals/draft")
    def assistant_proposal_draft(req: ProposalDraft) -> dict[str, Any]:
        return lifecycle_call(assistant.save_proposal_as_draft, req.domain, req.object, req.spec_yaml, req.checked)

    @app.get("/api/samples")
    def samples() -> list[dict[str, str]]:
        return [{"name": k, "description": v} for k, v in catalog.SAMPLES.items()]

    @app.post("/api/spec/preview")
    def spec_preview(req: SpecPreviewRequest) -> dict[str, Any]:
        published = None
        if req.compare_to:
            domain, _, name = req.compare_to.partition("/")
            published = obj(domain, name)
        return catalog.preview_spec(req.spec, published, settings)

    @app.get("/api/spec-schema")
    def spec_schema() -> dict[str, Any]:
        return json_schema()

    # Models: base and master built from several objects (D50 to D52) -----------------------------
    def model_call(fn, *args, **kwargs) -> Any:
        try:
            return fn(*args, **kwargs)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=modelling.validation_errors(exc)) from exc
        except modelling.ModelError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:  # an unknown engine name
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/models/format-sql")
    def model_format_sql(req: SqlText) -> dict[str, str]:
        return {"sql": format_sql(req.sql)}

    @app.get("/api/model-skills")
    def model_skills() -> list[dict[str, Any]]:
        return model_agent.list_skills()

    @app.get("/api/domains/{domain}/models")
    def models(domain: str) -> list[dict[str, Any]]:
        return model_call(modelling.list_models, settings, domain)

    @app.get("/api/domains/{domain}/model-inputs")
    def model_inputs(domain: str) -> dict[str, Any]:
        return model_call(modelling.input_catalog, settings, domain)

    @app.get("/api/domains/{domain}/catalog-card/{ref}")
    def catalog_card(domain: str, ref: str, column: str | None = None) -> dict[str, Any]:
        """A table or column named in a request flag or file, for the reviewer to check (D160)."""
        return model_call(object_card.card, settings, domain, ref, column)

    @app.post("/api/domains/{domain}/models/suggest")
    def model_suggest(domain: str, req: ModelInputs) -> dict[str, Any]:
        return model_call(modelling.suggest, settings, domain, req.model, req.layer, req.inputs)

    @app.post("/api/domains/{domain}/models/agent")
    def model_agent_draft(domain: str, req: ModelAgentRequest) -> dict[str, Any]:
        return model_call(model_agent.agent_draft, settings, domain, req.model, req.layer, req.inputs,
                          req.skill, req.prompt)

    @app.post("/api/domains/{domain}/models/preview")
    def model_preview(domain: str, req: ModelBody) -> dict[str, Any]:
        return model_call(modelling.preview, settings, domain, req.spec, engine=req.engine, log_id=req.log_id,
                          params=req.params)

    def import_call(fn, *args, **kwargs) -> Any:
        try:
            return model_call(fn, *args, **kwargs)
        except legacy_import.ImportError_ as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/domains/{domain}/models/import/analyse")
    def model_import_analyse(domain: str, req: LegacyImportBody) -> dict[str, Any]:
        return import_call(legacy_import.analyse, settings, domain, req.script, req.model, req.layer, req.mapping,
                           req.source, req.arguments)

    def import_source_call(fn, *args, **kwargs) -> Any:
        try:
            return fn(*args, **kwargs)
        except import_sources.SourceError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/domains/{domain}/models/import/glue-jobs")
    def model_import_glue_jobs(domain: str, profile: str | None = None, region: str | None = None,
                               search: str = "") -> dict[str, Any]:
        catalog.load_domain(settings, domain)
        return import_source_call(import_sources.list_glue_jobs, profile, region, search)

    @app.post("/api/domains/{domain}/models/import/glue-job")
    def model_import_glue_job(domain: str, req: GlueJobPick) -> dict[str, Any]:
        catalog.load_domain(settings, domain)
        return import_source_call(import_sources.fetch_glue_job, req.profile, req.region, req.name)

    @app.get("/api/domains/{domain}/models/import/repo-files")
    def model_import_repo_files(domain: str, repo: str, search: str = "") -> dict[str, Any]:
        return import_source_call(import_sources.repo_files, settings, domain, repo, search)

    @app.post("/api/domains/{domain}/models/import/repo-file")
    def model_import_repo_file(domain: str, req: RepoFilePick) -> dict[str, Any]:
        return import_source_call(import_sources.fetch_repo_file, settings, domain, req.repo, req.path)

    @app.post("/api/domains/{domain}/models/import/draft")
    def model_import_draft(domain: str, req: LegacyImportBody) -> dict[str, Any]:
        return import_call(legacy_import.create_draft, settings, domain, req.script, req.model, req.layer,
                           req.mapping, req.key, req.source, req.arguments)

    @app.get("/api/domains/{domain}/models/{model}")
    def model_detail(domain: str, model: str) -> dict[str, Any]:
        return model_call(modelling.model_detail, settings, domain, model)

    @app.put("/api/domains/{domain}/models/{model}")
    def model_save(domain: str, model: str, req: ModelBody) -> dict[str, Any]:
        return model_call(modelling.save_model_from_client, settings, domain, {**req.spec, "model": model},
                          req.earlier, req.keep_versions)

    @app.post("/api/domains/{domain}/models/sql-parts")
    def model_sql_parts(domain: str, req: SqlPartsBody) -> dict[str, Any]:
        """The model's SQL as parts for the Visual tab, after one edit if there is one (D197)."""
        return model_call(modelling.sql_parts, settings, domain, req.spec, req.edit)

    @app.post("/api/domains/{domain}/models/rewrite-checks")
    def model_rewrite_checks(domain: str, req: ModelBody) -> dict[str, Any]:
        """Ask the agent to rewrite the checks that use columns that do not exist (D202). Saves nothing."""
        return model_call(check_rewrite.rewrite, settings, domain, req.spec, req.params)

    @app.post("/api/domains/{domain}/models/changed-rows")
    def model_changed_rows(domain: str, req: ModelBody) -> dict[str, Any]:
        return model_call(modelling.changed_rows_options, settings, domain, req.spec)

    @app.post("/api/domains/{domain}/models/keep-history")
    def model_keep_history(domain: str, req: ModelBody) -> dict[str, Any]:
        """For a model that may not be saved yet: its table now, and the columns that should start no version (D214)."""
        return model_call(modelling.history_options, settings, domain, req.spec)

    @app.post("/api/domains/{domain}/models/link-options")
    def model_link_options(domain: str, req: ModelBody) -> dict[str, Any]:
        """The surrogate key that PRISM proposes, and the models that this one can point to (D216). Saves nothing."""
        return model_call(modelling.link_options, settings, domain, req.spec)

    @app.post("/api/domains/{domain}/models/day-check-lines")
    def model_day_check_lines(domain: str, req: ModelBody) -> dict[str, Any]:
        """The lines PRISM proposes for the end of day check of this model (D209). Saves nothing."""
        return model_call(day_check_models.propose, settings, {**req.spec, "domain": domain})

    @app.post("/api/domains/{domain}/models/{model}/check-changed")
    def model_check_changed(domain: str, model: str) -> dict[str, Any]:
        return model_call(changed_check.check, settings, domain, model)

    @app.post("/api/domains/{domain}/models/{model}/live")
    def model_make_live(domain: str, model: str, req: LiveMartBody) -> dict[str, Any]:
        """Save the draft of a live mart that follows this model (D211)."""
        return model_call(live_model.make, settings, domain, model, values=req.values, key=req.key, where=req.where,
                          name=req.name)

    @app.post("/api/domains/{domain}/models/{model}/publish")
    def model_publish(domain: str, model: str) -> dict[str, Any]:
        return model_call(modelling.publish_model, settings, domain, model)

    @app.delete("/api/domains/{domain}/models/{model}")
    def model_delete(domain: str, model: str) -> dict[str, Any]:
        user = auth.current_user.get() or {}
        return model_call(modelling.delete_model, settings, domain, model, actor=user.get("name") or user.get("username"))

    # Requests (D134) ---------------------------------------------------------------------------
    def actor() -> str | None:
        user = auth.current_user.get() or {}
        return user.get("name") or user.get("username")

    def request_call(fn, *args, **kwargs) -> Any:
        try:
            out = fn(*args, **kwargs)
            if isinstance(out, dict) and "stage" in out and "flags" in out:
                out = change_requests.for_viewer(out, actor())
            return out
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except work_items.WorkItemsUnavailable as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (change_requests.RequestError, work_items.WorkItemsError) as exc:
            raise HTTPException(status_code=422 if isinstance(exc, work_items.WorkItemsError) else 409,
                                detail=str(exc)) from exc

    @app.get("/api/domains/{domain}/requests")
    def requests_list(domain: str, model: str | None = None) -> list[dict[str, Any]]:
        return request_call(change_requests.list_requests, settings, domain, model)

    @app.post("/api/domains/{domain}/requests")
    def request_create(domain: str, req: RequestCreate) -> dict[str, Any]:
        return request_call(change_requests.create_request, settings, domain, req.text, model=req.model or None,
                            story=req.story or None, layer=req.layer or None, kind=req.type or None, actor=actor())

    @app.get("/api/domains/{domain}/requests/{req_id}")
    def request_get(domain: str, req_id: str) -> dict[str, Any]:
        return request_call(change_requests.get_request, settings, domain, req_id)

    @app.delete("/api/domains/{domain}/requests/{req_id}")
    def request_delete(domain: str, req_id: str, model_draft: str = "keep") -> dict[str, Any]:
        return request_call(change_requests.delete_request, settings, domain, req_id, actor(),
                            model_draft="remove" if model_draft == "remove" else "keep")

    @app.get("/api/domains/{domain}/requests/{req_id}/delete-plan")
    def request_delete_plan(domain: str, req_id: str) -> dict[str, Any]:
        return request_call(change_requests.delete_plan, settings, domain, req_id)

    @app.get("/api/domains/{domain}/requests/{req_id}/rollback-plan")
    def request_rollback_plan(domain: str, req_id: str) -> dict[str, Any]:
        return request_call(change_requests.rollback_plan, settings, domain, req_id)

    @app.post("/api/domains/{domain}/requests/{req_id}/rollback")
    def request_rollback(domain: str, req_id: str, req: RequestText) -> dict[str, Any]:
        return request_call(change_requests.rollback_request, settings, domain, req_id, req.text, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/archive")
    def request_archive(domain: str, req_id: str) -> dict[str, Any]:
        return request_call(change_requests.archive_request, settings, domain, req_id, actor=actor())

    @app.get("/api/domains/{domain}/requests/{req_id}/files/{name}/{version}")
    def request_file_version(domain: str, req_id: str, name: str, version: int) -> dict[str, Any]:
        return request_call(change_requests.file_version, settings, domain, req_id, name, version)

    @app.put("/api/domains/{domain}/requests/{req_id}/files/{name}")
    def request_file_edit(domain: str, req_id: str, name: str, req: RequestFileEdit) -> dict[str, Any]:
        return request_call(change_requests.edit_file, settings, domain, req_id, name, req.content,
                            note=req.note, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/messages")
    def request_message(domain: str, req_id: str, req: RequestText) -> dict[str, Any]:
        return request_call(change_requests.send_message, settings, domain, req_id, req.text, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/questions/{question_id}")
    def request_answer(domain: str, req_id: str, question_id: str, req: RequestAnswer) -> dict[str, Any]:
        return request_call(change_requests.answer_question, settings, domain, req_id, question_id,
                            req.answer, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/sources")
    def request_source(domain: str, req_id: str, req: RequestSource) -> dict[str, Any]:
        return request_call(change_requests.add_source, settings, domain, req_id, req.kind, name=req.name,
                            text=req.text, ref=req.ref, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/submit")
    def request_submit(domain: str, req_id: str, req: RequestHandOver | None = None) -> dict[str, Any]:
        return request_call(change_requests.submit_intent, settings, domain, req_id, actor=actor(),
                            assignee=req.assignee if req else None)

    @app.post("/api/domains/{domain}/requests/{req_id}/accept")
    def request_accept(domain: str, req_id: str, req: RequestHandOver | None = None) -> dict[str, Any]:
        return request_call(change_requests.accept, settings, domain, req_id, actor=actor(),
                            assignee=req.assignee if req else None)

    @app.post("/api/domains/{domain}/requests/{req_id}/assign")
    def request_assign(domain: str, req_id: str, req: RequestAssign) -> dict[str, Any]:
        return request_call(change_requests.assign, settings, domain, req_id, req.user, actor=actor(),
                            stage=req.stage or None)

    @app.get("/api/people")
    def people_list() -> dict[str, Any]:
        try:
            everyone, error = people.list_people(settings), None
        except people.PeopleUnavailable as exc:
            everyone, error = [], str(exc)
        return {"source": people.source(settings), "people": everyone, "error": error}

    @app.post("/api/domains/{domain}/requests/{req_id}/send-back")
    def request_send_back(domain: str, req_id: str, req: RequestText) -> dict[str, Any]:
        return request_call(change_requests.send_back, settings, domain, req_id, req.text, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/spec-change")
    def request_spec_change(domain: str, req_id: str, req: RequestText) -> dict[str, Any]:
        return request_call(change_requests.reopen_spec, settings, domain, req_id, req.text, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/flags/{flag_id}/resolve")
    def request_resolve_flag(domain: str, req_id: str, flag_id: str, req: RequestFlagDecision) -> dict[str, Any]:
        return request_call(change_requests.resolve_flag, settings, domain, req_id, flag_id,
                            req.text, actor=actor(), change=req.change)

    @app.post("/api/domains/{domain}/requests/{req_id}/late-review")
    def request_late_review(domain: str, req_id: str, req: RequestText) -> dict[str, Any]:
        return request_call(change_requests.late_review, settings, domain, req_id, req.text, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/withdraw-approval")
    def request_withdraw_approval(domain: str, req_id: str, req: RequestText) -> dict[str, Any]:
        return request_call(change_requests.withdraw_approval, settings, domain, req_id, req.text, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/flags/use-all")
    def request_use_all(domain: str, req_id: str) -> dict[str, Any]:
        return request_call(change_requests.use_suggestion, settings, domain, req_id, None, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/flags/{flag_id}/use")
    def request_use_suggestion(domain: str, req_id: str, flag_id: str) -> dict[str, Any]:
        return request_call(change_requests.use_suggestion, settings, domain, req_id, flag_id, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/flags/{flag_id}/reopen")
    def request_reopen_flag(domain: str, req_id: str, flag_id: str) -> dict[str, Any]:
        return request_call(change_requests.reopen_flag, settings, domain, req_id, flag_id, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/checks/{check_id}")
    def request_confirm_check(domain: str, req_id: str, check_id: str, req: RequestCheck) -> dict[str, Any]:
        return request_call(change_requests.confirm_check, settings, domain, req_id, check_id, req.result, req.note,
                            actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/draft")
    def request_draft_stage(domain: str, req_id: str) -> dict[str, Any]:
        return request_call(change_requests.draft_stage, settings, domain, req_id, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/checks/{check_id}/suggest")
    def request_check_suggest(domain: str, req_id: str, check_id: str) -> dict[str, Any]:
        return request_call(change_requests.suggest_check, settings, domain, req_id, check_id, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/checks/{check_id}/automate")
    def request_check_automate(domain: str, req_id: str, check_id: str, body: RequestCheckQuery) -> dict[str, Any]:
        return request_call(change_requests.automate_check, settings, domain, req_id, check_id, body.sql,
                            actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/checks/{check_id}/manual")
    def request_check_manual(domain: str, req_id: str, check_id: str) -> dict[str, Any]:
        return request_call(change_requests.manual_check, settings, domain, req_id, check_id, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/checks/{check_id}/fix-plan")
    def request_fix_plan(domain: str, req_id: str, check_id: str) -> dict[str, Any]:
        return request_call(change_requests.fix_plan, settings, domain, req_id, check_id, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/checks/{check_id}/fix")
    def request_apply_fix(domain: str, req_id: str, check_id: str, body: RequestFix) -> dict[str, Any]:
        return request_call(change_requests.apply_fix, settings, domain, req_id, check_id, body.option,
                            actor=actor(), text=body.text, checked=body.checked)

    @app.post("/api/domains/{domain}/requests/{req_id}/checks/{check_id}/fix/undo")
    def request_unqueue_fix(domain: str, req_id: str, check_id: str) -> dict[str, Any]:
        return request_call(change_requests.unqueue_fix, settings, domain, req_id, check_id, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/check-query")
    def request_check_try(domain: str, req_id: str, body: RequestCheckQuery) -> dict[str, Any]:
        return request_call(change_requests.try_check, settings, domain, req_id, body.sql)

    @app.post("/api/domains/{domain}/requests/{req_id}/new-model")
    def request_new_model(domain: str, req_id: str) -> dict[str, Any]:
        return request_call(change_requests.build_new_model, settings, domain, req_id, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/examples")
    def request_examples(domain: str, req_id: str) -> dict[str, Any]:
        return request_call(change_requests.write_examples, settings, domain, req_id, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/examples/{example}/read")
    def request_read_example(domain: str, req_id: str, example: str) -> dict[str, Any]:
        return request_call(change_requests.read_example, settings, domain, req_id, example, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/report")
    def request_report(domain: str, req_id: str) -> dict[str, Any]:
        return request_call(change_requests.refresh_report, settings, domain, req_id, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/use-model")
    def request_use_model(domain: str, req_id: str) -> dict[str, Any]:
        return request_call(change_requests.use_saved_model, settings, domain, req_id, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/verify")
    def request_verify(domain: str, req_id: str) -> dict[str, Any]:
        return request_call(change_requests.rerun_verify, settings, domain, req_id, actor=actor())

    @app.post("/api/domains/{domain}/requests/{req_id}/pull-request")
    def request_pull_request(domain: str, req_id: str, req: RequestPull) -> dict[str, Any]:
        return request_call(change_requests.open_pull_request, settings, domain, req_id, actor=actor(),
                            adapter=req.adapter, repo=req.repo)

    @app.get("/api/request-templates")
    def request_templates() -> list[dict[str, Any]]:
        return request_agent.list_templates()

    @app.get("/api/work-items/stories")
    def work_item_stories(q: str = "") -> list[dict[str, Any]]:
        try:
            return work_items.search_stories(settings, q)
        except work_items.WorkItemsUnavailable as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    # Access (D169): roles, what each may do, the groups PRISM proposes to IS, and where people come from.
    def access_guard(request: Request) -> None:
        if not settings_store.is_local_client(request.client.host if request.client else None):
            raise HTTPException(status_code=403, detail="Settings can only be changed from this machine")
        why = access.can_manage(settings, actor())
        if why:
            raise HTTPException(status_code=403, detail=why)

    def access_call(fn, *args) -> dict[str, Any]:
        try:
            return fn(settings, *args)
        except access.AccessError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/access")
    def access_view() -> dict[str, Any]:
        return access.view(settings)

    # Asset locks (D171) ------------------------------------------------------------------------------------
    @app.get("/api/domains/{domain}/locks")
    def lock_list(domain: str) -> list[dict[str, Any]]:
        return asset_locks.locks(settings, domain)

    @app.get("/api/domains/{domain}/locks/{kind}/{name}")
    def lock_page(domain: str, kind: str, name: str) -> dict[str, Any]:
        return lock_call(asset_locks.page, settings, kind, domain, name, actor())

    @app.post("/api/domains/{domain}/locks/{kind}/{name}/open")
    def lock_open(domain: str, kind: str, name: str, req: dict[str, Any]) -> dict[str, Any]:
        return asset_locks.open_for_change(settings, kind, domain, name, str(req.get("engineer") or ""),
                                           str(req.get("reason") or ""), actor(), str(req.get("no_engineer") or ""))

    @app.post("/api/domains/{domain}/locks/{kind}/{name}/correct")
    def lock_correct(domain: str, kind: str, name: str, req: dict[str, Any]) -> dict[str, Any]:
        return asset_locks.correct(settings, kind, domain, name, str(req.get("reason") or ""), actor())

    @app.post("/api/domains/{domain}/locks/{kind}/{name}/hand-over")
    def lock_hand_over(domain: str, kind: str, name: str, req: dict[str, Any]) -> dict[str, Any]:
        return asset_locks.hand_over(settings, kind, domain, name, str(req.get("to") or ""), actor())

    @app.post("/api/domains/{domain}/locks/{kind}/{name}/release")
    def lock_release(domain: str, kind: str, name: str, req: dict[str, Any]) -> dict[str, Any]:
        return asset_locks.release(settings, kind, domain, name, str(req.get("reason") or ""), actor())

    def lock_call(fn, *args) -> dict[str, Any]:
        """Reading a lock: an unknown kind or asset is not found, not refused."""
        try:
            return fn(*args)
        except asset_locks.LockError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    @app.put("/api/access/source")
    def access_source(request: Request, req: dict[str, Any]) -> dict[str, Any]:
        access_guard(request)
        return access_call(access.set_source, str(req.get("source") or ""))

    @app.post("/api/access/groups/sent")
    def access_groups_sent(request: Request, req: dict[str, Any]) -> dict[str, Any]:
        access_guard(request)
        return access_call(access.mark_sent, [str(n) for n in req.get("names") or []])

    @app.get("/api/access/groups.csv")
    def access_groups_csv() -> Response:
        return Response(access.groups_csv(settings), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="prism-groups.csv"'})

    @app.put("/api/access/request-types/{key}")
    def access_request_type(key: str, request: Request, req: dict[str, Any]) -> dict[str, Any]:
        access_guard(request)
        return access_call(access.set_request_type, key, req)

    @app.put("/api/access/groups/{name}")
    def access_group(name: str, request: Request, req: dict[str, Any]) -> dict[str, Any]:
        access_guard(request)
        return access_call(access.set_real_name, name, req.get("real_name"))

    @app.get("/api/settings/work-items")
    def work_items_settings() -> dict[str, Any]:
        return work_items.view(settings)

    @app.put("/api/settings/work-items")
    def save_work_items_settings(request: Request, req: dict[str, Any]) -> dict[str, Any]:
        if not settings_store.is_local_client(request.client.host if request.client else None):
            raise HTTPException(status_code=403, detail="Settings can only be changed from this machine")
        try:
            return work_items.save(settings, req)
        except settings_store.SettingsLocked as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except work_items.WorkItemsError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/settings/work-items/{service}/test")
    def test_work_items(service: str) -> dict[str, Any]:
        try:
            return work_items.test_connection(settings, service)
        except work_items.WorkItemsError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/domains/{domain}/models/{model}/draft")
    def model_discard(domain: str, model: str) -> dict[str, Any]:
        return {"detail": model_call(modelling.discard_draft, settings, domain, model)}

    @app.post("/api/domains/{domain}/models/{model}/run")
    def model_run(domain: str, model: str, engine: str | None = None, log_id: str | None = None,
                  business_date: str | None = None, all_rows: bool = False) -> dict[str, Any]:
        params = {"business_date": business_date} if business_date else None
        return model_call(modelling.run_model, settings, domain, model, engine=engine, log_id=log_id, params=params,
                          all_rows=all_rows)

    @app.get("/api/domains/{domain}/models/{model}/history")
    def model_history(domain: str, model: str) -> dict[str, Any]:
        """The same for a saved model."""
        return model_call(modelling.history, settings, domain, model)

    @app.get("/api/domains/{domain}/models/{model}/versions-of-row")
    def model_versions_of_row(domain: str, model: str, key_hash: str, engine: str | None = None) -> dict[str, Any]:
        return model_call(modelling.versions_of_row, settings, domain, model, key_hash, engine)

    @app.get("/api/domains/{domain}/models/{model}/fill-history")
    def model_fill_plan(domain: str, model: str, engine: str | None = None, first: date | None = None,
                        every: fill_history.Every = "day") -> dict[str, Any]:
        """What Fill history will do. It reads the days of every version in the datalake, so ask for it only when it is shown."""
        return model_call(fill_history.plan, settings, domain, model, engine, first, every)

    @app.get("/api/domains/{domain}/models/{model}/fill-history/progress")
    def model_fill_progress(domain: str, model: str) -> dict[str, Any]:
        return {"running": model_call(fill_history.progress, settings, domain, model)}

    @app.post("/api/domains/{domain}/models/{model}/fill-history", status_code=202)
    def model_fill_start(domain: str, model: str, req: FillHistory) -> dict[str, Any]:
        return {"running": model_call(fill_history.start, settings, domain, model, req.engine, req.first, req.every)}

    @app.delete("/api/domains/{domain}/models/{model}/fill-history")
    def model_fill_stop(domain: str, model: str) -> dict[str, Any]:
        return {"running": model_call(fill_history.stop, settings, domain, model)}

    @app.get("/api/domains/{domain}/models/{model}/data")
    def model_data(domain: str, model: str, engine: str | None = None) -> dict[str, Any]:
        return model_call(modelling.model_data, settings, domain, model, engine=engine)

    # Query panel (D102): read-only SELECT over the domain's local tables, and saved queries ------------------
    def query_call(fn, *args, **kwargs) -> Any:
        try:
            return fn(*args, **kwargs)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except (query_ops.QueryError, modelling.ModelError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ValueError as exc:  # an unknown engine name
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    def _user_name() -> str | None:
        user = auth.current_user.get()
        return (user or {}).get("name") or (user or {}).get("username")

    @app.get("/api/domains/{domain}/query/tables")
    def query_tables(domain: str, engine: str | None = None) -> dict[str, Any]:
        return query_call(query_ops.list_tables, settings, domain, engine=engine)

    @app.get("/api/domains/{domain}/query/starter")
    def query_starter(domain: str, object: str | None = None, model: str | None = None,  # noqa: A002
                      batch_id: str | None = None, layer: str | None = None, engine: str | None = None) -> dict[str, Any]:
        return query_call(query_ops.starter, settings, domain, object=object, model=model, batch_id=batch_id,
                          layer=layer, engine=engine)

    @app.post("/api/domains/{domain}/query")
    def query_run(domain: str, req: QueryRun) -> dict[str, Any]:
        return query_call(query_ops.run_query, settings, domain, req.sql, limit=req.limit, engine=req.engine)

    @app.get("/api/domains/{domain}/saved-queries")
    def saved_queries(domain: str, kind: str | None = None, ref: str | None = None) -> list[dict[str, Any]]:
        return query_call(query_ops.list_saved, settings, domain, kind, ref)

    @app.post("/api/domains/{domain}/saved-queries")
    def saved_query_create(domain: str, req: SavedQueryBody) -> dict[str, Any]:
        return query_call(query_ops.save_query, settings, domain, name=req.name, sql=req.sql, kind=req.kind,
                          ref=req.ref, description=req.description, user=_user_name())

    @app.put("/api/domains/{domain}/saved-queries/{query_id}")
    def saved_query_update(domain: str, query_id: str, req: SavedQueryBody) -> dict[str, Any]:
        return query_call(query_ops.save_query, settings, domain, name=req.name, sql=req.sql, kind=req.kind,
                          ref=req.ref, description=req.description, query_id=query_id, user=_user_name())

    @app.delete("/api/domains/{domain}/saved-queries/{query_id}")
    def saved_query_delete(domain: str, query_id: str) -> dict[str, Any]:
        return query_call(query_ops.delete_saved, settings, domain, query_id)

    # Run groups (D80, D91) ------------------------------------------------------------------------------------

    def group_call(fn, *args, **kwargs) -> Any:
        try:
            return fn(settings, *args, **kwargs)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=modelling.validation_errors(exc)) from exc
        except (run_groups.RunGroupError, domain_publish.PublishError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except catalog.EngineUnavailable as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:  # an unknown engine name
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Workflows (D94, D117) ------------------------------------------------------------------------
    def workflow_call(fn, *args, **kwargs) -> Any:
        try:
            return fn(*args, **kwargs)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=workflows.validation_errors(exc)) from exc
        except (workflows.WorkflowError, model_steps.StepError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except catalog.EngineUnavailable as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/domains/{domain}/workflows")
    def workflow_list(domain: str) -> list[dict[str, Any]]:
        return workflow_call(workflows.list_workflows, settings, domain)

    @app.post("/api/domains/{domain}/workflows/preview")
    def workflow_preview(domain: str, req: WorkflowBody) -> dict[str, Any]:
        return workflow_call(workflows.preview, settings, domain, req.spec)

    @app.post("/api/domains/{domain}/workflows/rename-node")
    def workflow_rename_node(domain: str, req: WorkflowRename) -> dict[str, Any]:
        return {"spec": workflows.rename_node(req.spec, req.old, req.new)}

    @app.get("/api/domains/{domain}/workflows/{name}")
    def workflow_detail(domain: str, name: str) -> dict[str, Any]:
        return workflow_call(workflows.detail, settings, domain, name)

    @app.put("/api/domains/{domain}/workflows/{name}")
    def workflow_save(domain: str, name: str, req: WorkflowBody) -> dict[str, Any]:
        return workflow_call(workflows.save_draft, settings, domain, name, req.spec)

    @app.post("/api/domains/{domain}/workflows/{name}/publish")
    def workflow_publish(domain: str, name: str) -> dict[str, Any]:
        return workflow_call(workflows.publish, settings, domain, name)

    @app.delete("/api/domains/{domain}/workflows/{name}/draft")
    def workflow_discard(domain: str, name: str) -> dict[str, Any]:
        return {"detail": workflow_call(workflows.discard_draft, settings, domain, name)}

    @app.post("/api/domains/{domain}/workflows/{name}/run")
    def workflow_run(domain: str, name: str, req: WorkflowRunRequest) -> dict[str, Any]:
        return workflow_call(workflows.run_workflow, settings, domain, name, engine=req.engine,
                             business_date=req.business_date, params=req.params, ignore_waits=req.ignore_waits,
                             start_at=req.start_at, log_id=req.log_id)

    # Code lists (D218) ------------------------------------------------------------------------------
    def code_list_call(fn, *args) -> Any:
        try:
            return fn(*args)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=code_lists.validation_errors(exc)) from exc
        except code_lists.CodeListError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/domains/{domain}/code-lists")
    def code_list_list(domain: str) -> list[dict[str, Any]]:
        return code_list_call(code_lists.overview, settings, domain)

    @app.post("/api/domains/{domain}/code-lists/read-excel")
    async def code_list_read_excel(domain: str, request: Request) -> dict[str, Any]:
        """The values in an Excel file. Saves nothing."""
        return code_list_call(code_lists.from_excel, await request.body())

    @app.get("/api/domains/{domain}/code-lists/{name}")
    def code_list_detail(domain: str, name: str) -> dict[str, Any]:
        return code_list_call(code_lists.detail, settings, domain, name)

    @app.put("/api/domains/{domain}/code-lists/{name}")
    def code_list_save(domain: str, name: str, req: CodeListBody) -> dict[str, Any]:
        return code_list_call(code_lists.save, settings, domain, name, req.model_dump())

    @app.post("/api/domains/{domain}/code-lists/{name}/publish")
    def code_list_publish(domain: str, name: str) -> dict[str, Any]:
        return code_list_call(code_lists.publish, settings, domain, name)

    @app.delete("/api/domains/{domain}/code-lists/{name}/draft")
    def code_list_discard(domain: str, name: str) -> dict[str, Any]:
        return {"detail": code_list_call(code_lists.discard, settings, domain, name)}

    @app.delete("/api/domains/{domain}/code-lists/{name}")
    def code_list_delete(domain: str, name: str) -> dict[str, Any]:
        return code_list_call(code_lists.delete, settings, domain, name)

    @app.get("/api/domains/{domain}/code-lists/{name}/excel")
    def code_list_excel(domain: str, name: str) -> Response:
        return Response(code_list_call(code_lists.to_excel, settings, domain, name),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})

    @app.get("/api/domains/{domain}/run-groups")
    def run_group_list(domain: str) -> list[dict[str, Any]]:
        return group_call(run_groups.list_groups, domain)

    @app.get("/api/domains/{domain}/run-groups-candidates")
    def run_group_candidates(domain: str, group: str | None = None) -> list[dict[str, Any]]:
        return group_call(run_groups.candidates, domain, group)

    @app.post("/api/domains/{domain}/run-groups-preview")
    def run_group_preview(domain: str, req: RunGroupBody) -> dict[str, Any]:
        return group_call(run_groups.preview, domain, req.spec)

    @app.get("/api/domains/{domain}/run-groups/{group}")
    def run_group_detail(domain: str, group: str) -> dict[str, Any]:
        return group_call(run_groups.group_detail, domain, group)

    @app.put("/api/domains/{domain}/run-groups/{group}")
    def run_group_save(domain: str, group: str, req: RunGroupBody) -> dict[str, Any]:
        return group_call(run_groups.save_draft, domain, group, req.spec)

    @app.post("/api/domains/{domain}/run-groups/{group}/publish")
    def run_group_publish(domain: str, group: str) -> dict[str, Any]:
        return group_call(run_groups.publish, domain, group)

    @app.delete("/api/domains/{domain}/run-groups/{group}/draft")
    def run_group_discard(domain: str, group: str) -> dict[str, Any]:
        return {"detail": group_call(run_groups.discard_draft, domain, group)}

    @app.delete("/api/domains/{domain}/run-groups/{group}")
    def run_group_delete(domain: str, group: str) -> dict[str, Any]:
        return group_call(run_groups.delete_group, domain, group)

    @app.get("/api/domains/{domain}/run-groups/{group}/run-options")
    def run_group_run_options(domain: str, group: str) -> list[dict[str, Any]]:
        return group_call(run_groups.run_options, domain, group)

    @app.post("/api/domains/{domain}/run-groups/{group}/runs")
    def run_group_run(domain: str, group: str, req: RunGroupRun) -> dict[str, Any]:
        try:
            run = group_call(run_groups.run_group, domain, group, engine=req.engine,
                             business_date=req.business_date, force=req.force, inputs=req.inputs, only=req.only,
                             log_id=req.log_id)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001 - show the reason in the UI instead of a bare 500
            raise HTTPException(status_code=500, detail=f"Run failed: {type(exc).__name__}: {exc}") from exc
        return {"run": run, "group": group_call(run_groups.group_detail, domain, group)}

    @app.get("/api/domains/{domain}/run-groups/{group}/runs/{group_run_id}")
    def run_group_run_detail(domain: str, group: str, group_run_id: str) -> dict[str, Any]:
        return group_call(run_groups.group_run, domain, group, group_run_id)

    @app.get("/api/domains/{domain}/run-groups/{group}/domain-repo/preview")
    def run_group_repo_preview(domain: str, group: str, link: str | None = None) -> dict[str, Any]:
        return group_call(domain_publish.group_preview, domain, group, link)

    @app.post("/api/domains/{domain}/run-groups/{group}/domain-repo/publish")
    def run_group_repo_publish(domain: str, group: str, req: DomainPublish) -> dict[str, Any]:
        return group_call(domain_publish.open_group_pull_request, domain, group, req.link)

    @app.post("/api/domains/{domain}/run-groups/{group}/domain-repo/initialize")
    def run_group_repo_initialize(domain: str, group: str, req: DomainPublish) -> dict[str, Any]:
        return group_call(domain_publish.initialize_group_repo, domain, group, req.link)

    @app.get("/api/domains/{domain}/run-groups/{group}/domain-repo/status")
    def run_group_repo_status(domain: str, group: str) -> dict[str, Any]:
        return group_call(domain_publish.group_status, domain, group)

    @app.post("/api/local/reset")
    def reset() -> dict[str, Any]:
        try:
            left = catalog.reset_local_data(settings)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return {"status": "reset", "left": left}

    dist = web_dist or settings.root / "web" / "dist"
    if (dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            if path.startswith("api/"):
                raise HTTPException(status_code=404, detail="not found")
            if path in PUBLIC_FILES and (dist / path).is_file():  # files from web/public, such as the favicon
                return FileResponse(dist / path)
            # never cached: after a rebuild the browser must fetch the new index and its new hashed assets (D139)
            return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})

    return app
