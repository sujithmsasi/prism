"""Salesforce sources: sign in once, list the org's objects, import chosen objects as drafted specs (D110).

The flow the UI drives, like database sources (D49):

    a source system with a salesforce method -> sign in with Salesforce in a login window (D111), or save its
    connection (sign-in flow, My Domain URL, consumer key and secret, ...) under the method's connection_ref, or
    use the demo org -> test it (sign in and count the
    queryable objects) -> list the objects (already imported ones are marked) -> import the selected objects:
    each one's describe becomes a draft with typed columns, key Id, the SystemModstamp watermark and the delete
    modes the object supports (D107), ready to review in the spec editor.

Secrets never reach a spec, a job config, the repo or a log. Locally the connection is one JSON value kept
encrypted in PRISM's own store (secret_store, D111; a value set in the environment or .env is still read); in AWS
the Secrets Manager secret of the same name holds the same JSON, put there by the deployment for each environment,
never by PRISM, and the job config names only the secret (job_bundle.salesforce_block). In AWS, running Salesforce
extracts is LUMEN's (Bulk API, REST API and AppFlow in its 0.5.0, D155); locally, Run now on a Bulk API or REST API object pulls the records
itself with the same connection (salesforce_pull, D120).
"""

from __future__ import annotations

import os
import re
import secrets
import threading
import time
import urllib.parse
from typing import Any

from prism.connectors.salesforce import FLOWS, PASSWORD_FLOW_RETIRES, SECRET_FIELDS, Credentials, \
    SalesforceAuthError, SalesforceError, SalesforceSession
from prism.connectors.salesforce.auth import AUTHORIZE_PATH, DEFAULT_SCOPE, DEMO_HOST, authorize_url, explain, \
    pkce_pair
from prism.connectors.salesforce.client import exchange_code
from prism.core import catalog, lifecycle, local_systems, onboard, secret_store
from prism.core.config import Settings
from prism.core.onboard import GENERATED_TESTS
from prism.core.spec import SourceSystem

DEFAULT_API_VERSION = "68.0"  # Winter '27; config salesforce.api_version pins another
# Field types the Bulk API cannot return in a query: compound fields (their parts are fields of their own) and
# base64 bodies. They are left out of drafted columns, with the reason on the draft.
SKIPPED_TYPES = {"address": "compound field: its parts are columns of their own",
                 "location": "compound field: its latitude and longitude are columns of their own",
                 "base64": "file body: the Bulk API does not return base64 fields"}
STRING_TYPES = {"id", "reference", "string", "textarea", "picklist", "multipicklist", "combobox", "phone", "email",
                "url", "encryptedstring", "anytype", "time", "json", "datacategorygroupreference"}
WATERMARKS = ("SystemModstamp", "LastModifiedDate", "CreatedDate")  # first one the object has (D107)
DELETE_MODES = ("query_all", "key_compare", "none")


class SalesforceSourceError(ValueError):
    """A connection that is missing or does not work, or an object that cannot be imported; safe to show."""


# Systems and connections ----------------------------------------------------------------------------------

def salesforce_system(settings: Settings, domain: str, system: str, connection: str | None = None) -> SourceSystem:
    """The system, with a named connection (D124) standing in for the method's default connection_ref, so every
    function below reads and writes that connection's secret."""
    spec = catalog.load_domain(settings, domain)
    match = next((s for s in spec.source_systems if s.name == system), None)
    if match is None:
        raise catalog.NotFound(f"source system {domain}.{system} not found")
    method = match.method("salesforce")
    if not method:
        raise SalesforceSourceError(f"{system} has no Salesforce method; add Salesforce to the system first")
    if connection and connection != "default":
        named = next((c for c in method.connections or [] if c.name == connection), None)
        if named is None:
            raise SalesforceSourceError(f"{system} has no Salesforce connection named {connection}; add it on the "
                                        "Connection and objects tab")
        methods = [m.model_copy(update={"connection_ref": named.connection_ref, "connections": []})
                   if m.connector == "salesforce" else m for m in match.methods]
        match = match.model_copy(update={"methods": methods})
    return match


def connections(settings: Settings, domain: str, system: str) -> list[dict[str, Any]]:
    """The system's Salesforce connections: default first, then the named ones, each with whether it is signed in."""
    base = salesforce_system(settings, domain, system)
    method = base.method("salesforce")
    out = []
    for name, ref, description in [("default", method.connection_ref, None),
                                   *((c.name, c.connection_ref, c.description) for c in method.connections or [])]:
        try:
            configured = bool(read_secret(settings, ref)[0])
        except SalesforceSourceError:
            configured = False
        out.append({"name": name, "connection_ref": ref, "description": description, "configured": configured})
    return out


def _ref(system: SourceSystem) -> str:
    return system.connection_ref_for("salesforce") or ""


def api_version(settings: Settings) -> str:
    return str(settings.salesforce.get("api_version") or DEFAULT_API_VERSION)


def read_secret(settings: Settings, ref: str) -> tuple[str | None, str | None]:
    """(connection JSON, where it is kept): PRISM's encrypted store first (D111), then the environment or .env
    (a connection set there by hand, or saved before the store existed)."""
    if not ref:
        return None, None
    try:
        value = secret_store.get(settings, ref)
    except secret_store.SecretStoreError as exc:
        raise SalesforceSourceError(str(exc)) from exc
    if value:
        return value, "store"
    return local_systems.env_value(settings, ref)


def write_secret(settings: Settings, ref: str, value: str | None) -> None:
    """Keep the connection JSON encrypted in PRISM's store, and take any plain copy out of .env."""
    try:
        secret_store.put(settings, ref, value)
    except secret_store.SecretStoreError as exc:
        raise SalesforceSourceError(str(exc)) from exc
    if local_systems.env_file_value(settings, ref) is not None or os.environ.get(ref):
        local_systems.write_env(settings, ref, None)


def saved_credentials(settings: Settings, system: SourceSystem) -> Credentials | None:
    value = read_secret(settings, _ref(system))[0]
    if not value:
        return None
    try:
        return Credentials.from_json(value)
    except SalesforceAuthError as exc:
        raise SalesforceSourceError(f"{_ref(system)} does not hold a Salesforce connection: {exc}") from exc


def _require(settings: Settings, system: SourceSystem) -> Credentials:
    creds = saved_credentials(settings, system)
    if creds is None:
        raise SalesforceSourceError(f"the connection for {system.name} is not set. Add it on the source system's "
                                    f"Connection and objects tab, or set {_ref(system)} in .env")
    return creds


def session(settings: Settings, creds: Credentials, system: SourceSystem | None = None) -> SalesforceSession:
    """A session on the connection; with the system, a refresh token Salesforce rotates is saved back (D122)."""
    on_rotate = (lambda old, new: save_rotated_refresh_token(settings, system, old, new)) if system else None
    try:
        return SalesforceSession(creds, api_version=api_version(settings), on_rotate=on_rotate)
    except SalesforceAuthError as exc:
        raise SalesforceSourceError(str(exc)) from exc


def save_rotated_refresh_token(settings: Settings, system: SourceSystem, old: str, new: str) -> bool:
    """Keep the refresh token Salesforce issued in place of the saved one. Only the token changes, and only while
    the saved connection still holds the old one: a newer sign-in or edit is never overwritten."""
    saved = saved_credentials(settings, system)
    if saved is None or saved.flow != "refresh_token" or saved.refresh_token != old:
        return False
    from dataclasses import replace

    _store(settings, system, replace(saved, refresh_token=new))
    return True


def _flow_label(flow: str) -> str:
    return next((f["label"] for f in FLOWS if f["id"] == flow), flow)


def _warning(creds: Credentials | None) -> str | None:
    if creds and creds.flow == "password":
        return (f"The username-password flow retires for connected apps on {PASSWORD_FLOW_RETIRES} and newer orgs "
                "block it. Move to client credentials or JWT bearer on an external client app.")
    return None


def connection_view(settings: Settings, domain: str, system: str, *,
                    connection: str | None = None) -> dict[str, Any]:
    sys = salesforce_system(settings, domain, system, connection)
    creds: Credentials | None = None
    error = None
    try:
        value, source = read_secret(settings, _ref(sys))
    except SalesforceSourceError as exc:
        value, source, error = None, None, str(exc)
    if value:
        try:
            creds = Credentials.from_json(value)
        except SalesforceAuthError as exc:
            error = str(exc)
    return {
        "system": sys.name,
        "connection_ref": _ref(sys),
        "configured": creds is not None,
        "source": source,
        "error": error,
        "is_demo": bool(creds and creds.is_demo),
        "details": creds.public() if creds else None,
        "flow_label": _flow_label(creds.flow) if creds else None,
        "warning": _warning(creds),
        "flows": FLOWS,
        "api_version": api_version(settings),
        "demo_url": DEMO_HOST,
        "key_location": secret_store.key_location(),
    }


def resolve_credentials(saved: Credentials | None, details: dict[str, Any], default_client_id: str = ""
                        ) -> Credentials:
    """Credentials from the form. A blank field keeps the saved value when the instance URL is unchanged (so
    changing the username does not mean typing the secret again); fields the chosen flow does not use are dropped,
    so an old password does not linger in the secret after a move to client credentials."""
    new = Credentials.from_dict({k: v for k, v in details.items() if v not in (None, "")})
    if saved and (not new.instance_url or new.instance_url == saved.instance_url):
        for name in ("instance_url", "client_id", "username", "private_key_file", "audience", "api_version",
                     *SECRET_FIELDS):
            if not getattr(new, name):
                setattr(new, name, getattr(saved, name))
    if new.flow == "refresh_token" and not new.client_id:  # a pasted refresh token: the configured app's key
        new.client_id = default_client_id
    flow = next((f for f in FLOWS if f["id"] == new.flow), None)
    if flow is None:
        raise SalesforceSourceError(f"unknown sign-in flow {new.flow!r}")
    used = set(flow["needs"]) | {"instance_url", "api_version"}
    if new.flow == "password":
        used.add("security_token")
    if new.flow == "refresh_token":
        used |= {"client_secret", "username"}  # username: who signed in, shown on the form
    if new.flow == "jwt_bearer":
        used |= {"private_key_file", "audience"}
    for name in ("client_secret", "username", "password", "security_token", "private_key", "private_key_file",
                 "refresh_token", "audience"):
        if name not in used:
            setattr(new, name, "")
    try:
        new.check()
    except SalesforceAuthError as exc:
        raise SalesforceSourceError(str(exc)) from exc
    return new


def save_connection(settings: Settings, domain: str, system: str, details: dict[str, Any] | None, *,
                    connection: str | None = None) -> dict[str, Any]:
    """Keep the connection JSON, encrypted in PRISM's store, under the method's connection_ref (D111). Nothing
    given clears it."""
    sys = salesforce_system(settings, domain, system, connection)
    if not details:
        write_secret(settings, _ref(sys), None)
        return connection_view(settings, domain, system, connection=connection)
    creds = resolve_credentials(saved_credentials(settings, sys), details, oauth_config(settings)["client_id"])
    _store(settings, sys, creds)
    return connection_view(settings, domain, system, connection=connection)


def _store(settings: Settings, sys: SourceSystem, creds: Credentials) -> None:
    from prism.core import app_log

    for secret in creds.secrets():
        app_log.register_secret(secret)
    write_secret(settings, _ref(sys), creds.to_json())


def use_demo_org(settings: Settings, domain: str, system: str, *, connection: str | None = None) -> dict[str, Any]:
    """Point the system at the built-in demo org (no network), signing in with client credentials."""
    return save_connection(settings, domain, system, {"flow": "client_credentials", "instance_url": DEMO_HOST,
                                                      "client_id": "demo-consumer-key",
                                                      "client_secret": "demo-consumer-secret"},
                           connection=connection)


def _signed_in_with(creds: Credentials) -> str:
    if creds.flow == "refresh_token":
        return "Signed in with the saved refresh token" + (f" ({creds.username})" if creds.username else "")
    return f"Signed in with {_flow_label(creds.flow).lower()}"


def _test(settings: Settings, creds: Credentials, system: SourceSystem | None = None) -> dict[str, Any]:
    try:
        s = session(settings, creds, system)
        token = s.token(renew=True)
        objects = [o for o in s.describe_global() if o.get("queryable")]
    except (SalesforceSourceError, SalesforceAuthError, SalesforceError) as exc:
        return {"ok": False, "message": str(exc), "objects": 0, "warning": _warning(creds)}
    return {"ok": True, "objects": len(objects), "instance_url": token.instance_url, "api_version": s.api_version,
            "message": f"{_signed_in_with(creds)}: {len(objects)} queryable objects (API v{s.api_version})",
            "warning": _warning(creds)}


def test_connection(settings: Settings, domain: str, system: str,
                    details: dict[str, Any] | None = None, *, connection: str | None = None) -> dict[str, Any]:
    """Sign in with the saved connection, or with unsaved form values, and count the queryable objects."""
    sys = salesforce_system(settings, domain, system, connection)
    try:
        creds = (resolve_credentials(saved_credentials(settings, sys), details, oauth_config(settings)["client_id"])
                 if details else _require(settings, sys))
    except SalesforceSourceError as exc:
        return {"ok": False, "message": str(exc), "objects": 0, "warning": None}
    return _test(settings, creds, sys)


# Sign in with Salesforce (web server flow with PKCE, D111) ---------------------------------------------------

CALLBACK_PATH = "/api/salesforce/oauth/callback"
DEMO_LOGIN_PATH = "/api/salesforce/oauth/demo-login"
SIGN_IN_TTL_SECONDS = 600  # a login window left open longer starts again
_sign_ins: dict[str, dict[str, Any]] = {}  # state -> pending or finished sign-in; memory only, never logged
_sign_ins_lock = threading.Lock()


def oauth_config(settings: Settings) -> dict[str, str]:
    """config salesforce.oauth: client_id (the consumer key of the org's external client app for PRISM),
    client_secret_env (the env var holding its consumer secret, only when the app requires one), redirect_uri
    (when the app's callback URL is not this app's own), scope."""
    raw = (settings.salesforce or {}).get("oauth") or {}
    secret_env = str(raw.get("client_secret_env") or "")
    return {"client_id": str(raw.get("client_id") or ""), "client_secret_env": secret_env,
            "client_secret": local_systems.env_value(settings, secret_env)[0] or "" if secret_env else "",
            "redirect_uri": str(raw.get("redirect_uri") or ""), "scope": str(raw.get("scope") or DEFAULT_SCOPE)}


LOOPBACK_HOSTS = {"127.0.0.1", "::1", "0.0.0.0"}


def redirect_uri(settings: Settings, base_url: str) -> str:
    """The callback URL the org sends the person back to; it must be listed on the external client app.

    config salesforce.oauth.redirect_uri wins (an https URL when PRISM runs behind one). Otherwise it is this app's
    own URL, with a loopback address written as `localhost`: Salesforce accepts a plain http callback URL only for
    localhost, so `http://127.0.0.1:8010/...` cannot be saved on the app (D119)."""
    configured = oauth_config(settings)["redirect_uri"]
    if configured:
        return configured
    parsed = urllib.parse.urlsplit(base_url.rstrip("/"))
    if (parsed.hostname or "") in LOOPBACK_HOSTS:
        netloc = "localhost" + (f":{parsed.port}" if parsed.port else "")
        parsed = parsed._replace(netloc=netloc)
    return urllib.parse.urlunsplit(parsed).rstrip("/") + CALLBACK_PATH


def sign_in_setup(settings: Settings, domain: str, system: str, base_url: str, *,
                  connection: str | None = None) -> dict[str, Any]:
    """What the form shows next to Sign in with Salesforce: whether a consumer key is configured and the exact
    callback URL to put on the external client app."""
    salesforce_system(settings, domain, system, connection)
    cfg = oauth_config(settings)
    callback = redirect_uri(settings, base_url)
    parsed = urllib.parse.urlsplit(callback)
    warning = None
    if parsed.scheme == "http" and parsed.hostname != "localhost":
        warning = (f"Salesforce accepts an http callback URL only for localhost, so it will not save {callback} on "
                   "the app. Open PRISM on localhost, or set salesforce.oauth.redirect_uri to an https URL.")
    return {"client_id": _masked_id(cfg["client_id"]), "configured": bool(cfg["client_id"]),
            "callback_url": callback, "callback_warning": warning, "scope": cfg["scope"]}


def _masked_id(value: str) -> str:
    return Credentials(client_id=value).public()["client_id"] if value else ""


def _expire_sign_ins(now: float) -> None:
    for state in [k for k, v in _sign_ins.items() if now - v["created"] > SIGN_IN_TTL_SECONDS]:
        _sign_ins.pop(state, None)


def start_sign_in(settings: Settings, domain: str, system: str, instance_url: str, base_url: str,
                  client_id: str = "", client_secret: str = "", *, connection: str | None = None) -> dict[str, Any]:
    """Start the web server flow: a state and a PKCE pair kept here, and the org's login URL for the window.

    client_id / client_secret from the form's Advanced section win over config; another app's key never goes out
    with the configured app's secret."""
    salesforce_system(settings, domain, system, connection)
    cfg = oauth_config(settings)
    client_id, client_secret = client_id.strip(), client_secret.strip()
    if not client_id or client_id == cfg["client_id"]:
        client_id, client_secret = cfg["client_id"], client_secret or cfg["client_secret"]
    instance_url = (instance_url or "").strip().rstrip("/")
    if instance_url.startswith("mock://") and instance_url != DEMO_HOST:
        raise SalesforceSourceError(f"the only stand-in org is {DEMO_HOST}")
    try:
        Credentials(flow="refresh_token", instance_url=instance_url, client_id=client_id or "-",
                    refresh_token="-").check()
    except SalesforceAuthError as exc:
        raise SalesforceSourceError(str(exc)) from exc
    if not client_id and instance_url != DEMO_HOST:
        raise SalesforceSourceError(
            "No consumer key for Sign in with Salesforce. A Salesforce admin creates one external client app for "
            "PRISM in the org. Put its consumer key in config.yaml under salesforce.oauth.client_id, or enter it "
            "under Advanced on this form.")
    client_id = client_id or "demo-consumer-key"
    callback = redirect_uri(settings, base_url)
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(24)
    login_base = base_url.rstrip("/") + DEMO_LOGIN_PATH if instance_url == DEMO_HOST else instance_url
    url = authorize_url(instance_url, client_id, callback, state, challenge, cfg["scope"])
    if instance_url == DEMO_HOST:
        url = login_base + url[len(instance_url) + len(AUTHORIZE_PATH):]
    now = time.time()
    with _sign_ins_lock:
        _expire_sign_ins(now)
        _sign_ins[state] = {"domain": domain, "system": system, "connection": connection, "instance_url": instance_url,
                            "client_id": client_id, "client_secret": client_secret, "redirect_uri": callback,
                            "verifier": verifier, "created": now, "status": "pending", "message": None,
                            "username": None}
    return {"state": state, "authorize_url": url, "callback_url": callback, "expires_in": SIGN_IN_TTL_SECONDS}


def demo_authorize(query: dict[str, str]) -> str:
    """The demo org's login page allowing access: the callback URL with a one-time code, as Salesforce sends.

    Only for a demo sign-in PRISM started, and only back to that sign-in's own callback URL, as Salesforce checks
    the redirect URI against the app: the page never links anywhere a query string names."""
    from prism.connectors.salesforce.mock_org import demo_org

    state = query.get("state", "")
    with _sign_ins_lock:
        _expire_sign_ins(time.time())
        pending = _sign_ins.get(state)
        ok = (pending is not None and pending["status"] == "pending" and pending["instance_url"] == DEMO_HOST
              and query.get("redirect_uri") == pending["redirect_uri"]
              and query.get("client_id") == pending["client_id"])
        callback = pending["redirect_uri"] if ok else ""
    if not ok:
        raise SalesforceSourceError("no demo sign-in in progress for this link; start it again from PRISM")
    try:
        code = demo_org().authorize(query.get("client_id", ""), callback, query.get("code_challenge", ""))
    except ValueError as exc:
        raise SalesforceSourceError(str(exc)) from exc
    sep = "&" if "?" in callback else "?"
    return callback + sep + urllib.parse.urlencode({"code": code, "state": state})


def finish_sign_in(settings: Settings, state: str, code: str = "", error: str = "",
                   error_description: str = "") -> dict[str, Any]:
    """The callback: trade the code for a refresh token and save the connection (encrypted), once per state."""
    with _sign_ins_lock:
        _expire_sign_ins(time.time())
        pending = _sign_ins.get(state or "")
        if pending is None or pending["status"] != "pending":
            return {"status": "failed", "state": state,
                    "message": "This sign-in has expired or was already used. Start it again from PRISM."}
        pending["status"] = "exchanging"
    try:
        if error:
            raise SalesforceAuthError(explain(error, error_description, "refresh_token"))
        if not code:
            raise SalesforceAuthError("Salesforce sent no authorization code back")
        got = exchange_code(pending["instance_url"], pending["client_id"], code, pending["redirect_uri"],
                            pending["verifier"], client_secret=pending["client_secret"])
        details = {"flow": "refresh_token", "instance_url": got["instance_url"], "client_id": pending["client_id"],
                   "refresh_token": got["refresh_token"], "client_secret": pending["client_secret"],
                   "username": got["username"]}
        if pending["instance_url"] == DEMO_HOST:
            details["instance_url"] = DEMO_HOST
        # Only what this sign-in returned: nothing carries over from an earlier connection (an old app's secret
        # would make every refresh fail).
        sys = salesforce_system(settings, pending["domain"], pending["system"], pending.get("connection"))
        _store(settings, sys, resolve_credentials(None, details))
        result = {"status": "done", "username": got["username"] or None,
                  "message": f"Signed in{' as ' + got['username'] if got['username'] else ''}; the refresh token "
                             "is saved encrypted in PRISM."}
    except (SalesforceAuthError, SalesforceError, SalesforceSourceError, catalog.NotFound) as exc:
        result = {"status": "failed", "username": None, "message": str(exc)}
    except Exception as exc:  # noqa: BLE001 - the sign-in must always end, never stay "pending" for ten minutes
        import logging

        logging.getLogger("prism.salesforce").exception("Salesforce sign-in failed")
        result = {"status": "failed", "username": None,
                  "message": f"the sign-in failed unexpectedly ({type(exc).__name__}); see App logs and try again"}
    with _sign_ins_lock:
        pending.update(result, verifier="", client_secret="")
    return {"state": state, "domain": pending["domain"], "system": pending["system"], **result}


def sign_in_status(state: str) -> dict[str, Any]:
    """pending (window still open), done or failed, for the form polling while the login window is open."""
    with _sign_ins_lock:
        _expire_sign_ins(time.time())
        pending = _sign_ins.get(state or "")
        if pending is None:
            return {"status": "unknown", "message": "No sign-in in progress; start it again."}
        status = "pending" if pending["status"] == "exchanging" else pending["status"]
        return {"status": status, "message": pending["message"], "username": pending["username"]}


# Listing and describing objects ------------------------------------------------------------------------------

def category(entry: dict[str, Any]) -> str:
    name = str(entry.get("name", ""))
    for suffix, kind in (("ChangeEvent", "event"), ("History", "history"), ("Share", "share"), ("Feed", "feed")):
        if name.endswith(suffix):
            return kind
    return "custom" if entry.get("custom") else "standard"


def change_event_name(sobject: str) -> str:
    """Account -> AccountChangeEvent; Invoice__c -> Invoice__ChangeEvent (Salesforce's naming)."""
    return f"{sobject[:-3]}__ChangeEvent" if sobject.endswith("__c") else f"{sobject}ChangeEvent"


def _imported(settings: Settings, domain: str, system: str,
              connection: str | None = None) -> tuple[dict[str, str], dict[str, dict]]:
    """sObject (lowercase) -> object name for published objects, and -> open draft for new objects, among the
    objects that read through this connection (D124: two orgs can both have an Account)."""
    want = None if connection in (None, "default") else connection
    from prism.core.spec_io import load_object_spec

    objects: dict[str, str] = {}
    for name, path in catalog._object_paths(settings, domain).items():
        src = load_object_spec(path).source
        if src.connector == "salesforce" and src.system == system and src.connection == want:
            objects[src.sobject.lower()] = name
    drafts: dict[str, dict] = {}
    for d in lifecycle.list_drafts(settings, domain, open_only=True):
        src = (d.get("spec") or {}).get("source") or {}
        if (src.get("connector") == "salesforce" and src.get("system") == system
                and (src.get("connection") or None) in ({None, "default"} if want is None else {want})
                and d["object"] not in objects.values()):
            drafts[str(src.get("sobject", "")).lower()] = d
    return objects, drafts


def list_objects(settings: Settings, domain: str, system: str, *, connection: str | None = None) -> dict[str, Any]:
    """The org's queryable objects (change events left out), with record counts and what is in PRISM already."""
    sys = salesforce_system(settings, domain, system, connection)
    creds = _require(settings, sys)
    s = session(settings, creds, sys)
    objects, drafts = _imported(settings, domain, system, connection)
    try:
        entries = s.describe_global()
        events = {str(e.get("name")) for e in entries if category(e) == "event"}
        listed = [e for e in entries if e.get("queryable") and not e.get("deprecatedAndHidden")
                  and category(e) != "event"]
        try:
            counts = s.record_counts([str(e["name"]) for e in listed])
        except SalesforceError:  # counts are a nicety; a user without the permission still lists objects
            counts = {}
    except (SalesforceAuthError, SalesforceError) as exc:
        raise SalesforceSourceError(str(exc)) from exc
    out = []
    for e in sorted(listed, key=lambda e: str(e["name"]).lower()):
        name = str(e["name"])
        draft = drafts.get(name.lower())
        out.append({"name": name, "label": e.get("label") or name, "custom": bool(e.get("custom")),
                    "category": category(e), "replicateable": bool(e.get("replicateable")),
                    "cdc": change_event_name(name) in events, "rows": counts.get(name),
                    "object": objects.get(name.lower()), "draft_id": draft["id"] if draft else None,
                    "draft_object": draft["object"] if draft else None})
    return {"system": system, "instance_url": s.token().instance_url, "api_version": s.api_version,
            "is_demo": creds.is_demo, "objects": out}


def spec_type(field: dict[str, Any]) -> str | None:
    """The spec type for a Salesforce field type; None for a field the Bulk API cannot query."""
    kind = str(field.get("type", "")).lower()
    if kind in SKIPPED_TYPES:
        return None
    if kind == "boolean":
        return "boolean"
    if kind == "int":
        return "int"
    if kind == "long":
        return "bigint"
    if kind in ("currency", "percent", "double"):
        precision = int(field.get("precision") or 0) or 18
        scale = int(field.get("scale") or 0)
        precision = min(max(precision, scale, 1), 38)
        return f"decimal({precision},{min(scale, precision)})"
    if kind == "date":
        return "date"
    if kind == "datetime":
        return "timestamp"
    return "string"


def column_name(field_name: str) -> str:
    """Invoice_Amount__c -> invoice_amount; SystemModstamp -> system_modstamp."""
    return onboard.snake_case(re.sub(r"__c$", "", field_name)) or "column"


def delete_modes(field_names: set[str], watermark: str | None) -> tuple[list[str], str]:
    """The delete modes the object supports and the one to suggest (D107): query_all needs IsDeleted; an object
    whose only time is CreatedDate is append-only, so it tracks no deletes."""
    modes = (["query_all"] if "IsDeleted" in field_names else []) + ["key_compare", "none"]
    if "IsDeleted" in field_names:
        return modes, "query_all"
    return modes, "none" if watermark in (None, "CreatedDate") else "key_compare"


def plan_object(describe: dict[str, Any]) -> dict[str, Any]:
    """What a draft takes from a describe: columns, skipped fields, key, watermark and delete modes."""
    fields = list(describe.get("fields") or [])
    names = {str(f.get("name")) for f in fields}
    columns, skipped, used = [], [], set()
    for f in fields:
        type_name = spec_type(f)
        if type_name is None:
            skipped.append({"name": f["name"], "type": f.get("type"),
                            "reason": SKIPPED_TYPES[str(f.get("type", "")).lower()]})
            continue
        name = column_name(str(f["name"]))
        while name in used:
            name += "_2"
        used.add(name)
        label = str(f.get("label") or "")
        notes = [label] if label and label.lower() != name.replace("_", " ") else []
        if f.get("calculated"):
            notes.append("formula field: a change to its inputs elsewhere may not change SystemModstamp")
        columns.append({"name": name, "source": f["name"], "type": type_name,
                        "required": not f.get("nillable", True) or f["name"] == "Id", "pattern": None,
                        "time_zone_from": None, "description": "; ".join(notes) or None})
    watermark = next((w for w in WATERMARKS if w in names), None)
    modes, suggested = delete_modes(names, watermark)
    by_source = {c["source"]: c for c in columns}
    return {"columns": columns, "skipped": skipped, "has_id": "Id" in by_source,
            "key": [by_source["Id"]["name"]] if "Id" in by_source else [],
            "watermark": watermark, "watermark_column": by_source[watermark]["name"] if watermark else None,
            "delete_modes": modes, "deletes": suggested}


def describe_object(settings: Settings, domain: str, system: str, sobject: str, *,
                    connection: str | None = None) -> dict[str, Any]:
    """The object's fields and what an import would draft from them, without drafting anything."""
    sys = salesforce_system(settings, domain, system, connection)
    s = session(settings, _require(settings, sys), sys)
    try:
        desc = s.describe(sobject)
        events = {str(e.get("name")) for e in s.describe_global() if category(e) == "event"}
    except (SalesforceAuthError, SalesforceError) as exc:
        raise SalesforceSourceError(str(exc)) from exc
    plan = plan_object(desc)
    return {"name": desc.get("name", sobject), "label": desc.get("label"), "fields": len(desc.get("fields") or []),
            **plan, "cdc": change_event_name(sobject) in events,
            "channel": f"/data/{change_event_name(sobject)}"}


# Importing objects ------------------------------------------------------------------------------------------

def draft_from_describe(describe: dict[str, Any], *, domain: str, system: str, obj: str, owner: str,
                        api: str = "bulk_api", rows: int | None = None,
                        cached_rows: int | None = None) -> dict[str, Any]:
    """A rule-based spec from the object's describe (D107, D110). rows: SELECT COUNT() at import; cached_rows:
    Salesforce's cached /limits/recordCount figure, said to be approximate, when the exact count failed."""
    sobject = str(describe["name"])
    plan = plan_object(describe)
    if not plan["key"]:
        raise SalesforceSourceError(f"{sobject} has no Id field, so it has no key to merge on")
    incremental = plan["watermark"] is not None
    source: dict[str, Any] = {"system": system, "connector": "salesforce", "api": api, "sobject": sobject,
                              "extract": "incremental" if incremental else "full",
                              "watermark_column": plan["watermark_column"]}
    if api == "pubsub_api":
        source["channel"] = f"/data/{change_event_name(sobject)}"
    else:
        source["deletes"] = plan["deletes"]
    if api == "appflow":  # a generated flow, daily; the editor changes the schedule and the rest (D112)
        source["appflow"] = {"schedule": "rate(1days)"}
    wm = next((c for c in plan["columns"] if c["name"] == plan["watermark_column"]), None)
    if wm:
        wm["description"] = f"Last change time in Salesforce ({plan['watermark']}); incremental watermark"
    skipped = (" Left out: " + ", ".join(f"{s['name']} ({s['reason']})" for s in plan["skipped"]) + "."
               if plan["skipped"] else "")
    label = describe.get("label") or sobject
    return {
        "spec_version": 1,
        "domain": domain,
        "object": obj,
        "description": f"Imported from {system}: Salesforce object {label} ({sobject})"
                       + (f", {rows:,} records at import." if rows is not None else
                          f", about {cached_rows:,} records at import (Salesforce's cached count)."
                          if cached_rows is not None else ".") + skipped,
        "owner": owner,
        "source": source,
        "group": "custom" if describe.get("custom") else "standard",
        "tags": [] if incremental else ["full_load"],
        "freshness_tier": "near_real_time" if api == "pubsub_api" else "end_of_day",
        "load_mode": "incremental_file" if incremental else "full_file",
        "columns": plan["columns"],
        "key": plan["key"],
        "key_description": "Salesforce record Id: 18 characters, unique and never reused.",
        # A version takes effect at the record's own change time (D59, D107), not when the batch arrived.
        **({"datalake": {"history": "scd2", "effective_date": "column",
                         "effective_date_column": plan["watermark_column"]}} if incremental else {}),
        "base": {"enabled": False, "history": "scd2", "dedupe": "exact_duplicates", "description": None},
        "schema_change": "stop_and_flag",
        "tests": {"generated": list(GENERATED_TESTS), "business": []},
    }


def full_every_run(data: dict[str, Any]) -> None:
    """Make a drafted spec read the whole object on every run instead of a full first pull, then changes only."""
    data["source"]["extract"] = "full"
    data["source"]["watermark_column"] = None
    data["load_mode"] = "full_file"
    data["tags"] = sorted(set(data.get("tags") or []) | {"full_load"})
    data.pop("datalake", None)


def _object_name(sobject: str, taken: set[str]) -> str:
    stem = column_name(sobject)
    if stem not in taken:
        return stem
    n = 2
    while f"{stem}_{n}" in taken:
        n += 1
    return f"{stem}_{n}"


def import_objects(settings: Settings, domain: str, system: str, objects: list[dict[str, Any]], *,
                   publish: bool = False, connection: str | None = None) -> dict[str, Any]:
    """Draft a spec per selected object ({"name": "Account", "api": "bulk_api"}); with publish, approve and publish.

    Objects already in PRISM are reported and left alone; an object with an open draft returns that draft. A
    Pub/Sub object must have a change event channel. An AppFlow object gets a generated flow that runs daily
    (D112). Nothing runs here: Run now on a Bulk API or REST API object pulls its records (D120), an AppFlow
    object's Run now simulates its flow's output, and Pub/Sub objects run in LUMEN."""
    if not objects:
        raise SalesforceSourceError("select at least one object to import")
    dom = catalog.load_domain(settings, domain)
    sys = salesforce_system(settings, domain, system, connection)
    s = session(settings, _require(settings, sys), sys)
    in_prism, drafts = _imported(settings, domain, system, connection)
    taken = set(catalog._object_paths(settings, domain)) | {d["object"] for d in
                                                            lifecycle.list_drafts(settings, domain, open_only=True)}
    results: list[dict[str, Any]] = []
    try:
        entries = {str(e["name"]): e for e in s.describe_global()}
        wanted = [str(o.get("name", "")) for o in objects]
        counts: dict[str, int] = {}
        cached: dict[str, int] | None = None
        for name in wanted:  # SELECT COUNT() is exact; /limits/recordCount is a cached snapshot that can be far off
            if name not in entries or not entries[name].get("queryable"):
                continue
            try:
                counts[name] = s.count(name)
            except SalesforceError:
                if cached is None:
                    try:
                        cached = s.record_counts([n for n in wanted if n in entries])
                    except SalesforceError:
                        cached = {}
        for item in objects:
            name, api = str(item.get("name", "")), str(item.get("api") or "bulk_api")
            entry: dict[str, Any] = {"name": name, "api": api}
            results.append(entry)
            if api not in ("bulk_api", "rest_api", "pubsub_api", "appflow"):
                entry.update(status="error", message="import as bulk_api, rest_api, appflow or pubsub_api")
                continue
            if name not in entries or not entries[name].get("queryable"):
                entry.update(status="error", message=f"{name} is not a queryable object in this org")
                continue
            if name.lower() in in_prism:
                entry.update(status="exists", object=in_prism[name.lower()], message="already in PRISM")
                continue
            if name.lower() in drafts:
                d = drafts[name.lower()]
                entry.update(status="drafted", object=d["object"], draft_id=d["id"], message="an open draft exists")
                continue
            if api == "pubsub_api" and change_event_name(name) not in entries:
                entry.update(status="error", message=f"{name} has no change event channel; import it with the "
                                                     "Bulk API")
                continue
            wanted_obj = str(item.get("object") or "").strip()  # the New object wizard names it (D124)
            if wanted_obj and not re.fullmatch(r"[a-z][a-z0-9_]*", wanted_obj):
                entry.update(status="error", message=f"{wanted_obj}: use a snake_case object name")
                continue
            if wanted_obj and wanted_obj in taken:
                entry.update(status="error", message=f"{wanted_obj} is already used in {domain}")
                continue
            obj = wanted_obj or _object_name(name, taken)
            taken.add(obj)
            try:
                data = draft_from_describe(s.describe(name), domain=domain, system=system, obj=obj,
                                           owner=dom.owner, api=api, rows=counts.get(name),
                                           cached_rows=(cached or {}).get(name))
            except SalesforceSourceError as exc:
                entry.update(status="error", message=str(exc))
                continue
            if item.get("extract") == "full" and api != "pubsub_api":
                full_every_run(data)
            if connection and connection != "default":
                data["source"]["connection"] = connection
            draft = lifecycle.create_draft(settings, domain, obj, data, None, source="salesforce_import",
                                           extra={"drafter": "rules", "ai": None})
            entry.update(status="drafted", object=obj, draft_id=draft["id"],
                         message="drafted" if draft["valid"] else "drafted with validation errors")
    except (SalesforceAuthError, SalesforceError) as exc:
        raise SalesforceSourceError(str(exc)) from exc

    for entry in results:
        if not publish or entry["status"] != "drafted":
            continue
        try:
            catalog.approve_draft(settings, entry["draft_id"])
            catalog.publish_draft(settings, entry["draft_id"])
            entry.update(status="published", message="approved and published")
        except (lifecycle.LifecycleError, catalog.NotFound) as exc:
            entry["message"] = f"drafted; not published: {exc}"
    return {"results": results}
