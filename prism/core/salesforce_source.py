"""Salesforce sources: sign in once, list the org's objects, import chosen objects as drafted specs (D110).

The flow the UI drives, like database sources (D49):

    a source system with a salesforce method -> save its connection (sign-in flow, My Domain URL, consumer key and
    secret, ...) to .env under the method's connection_ref, or use the demo org -> test it (sign in and count the
    queryable objects) -> list the objects (already imported ones are marked) -> import the selected objects:
    each one's describe becomes a draft with typed columns, key Id, the SystemModstamp watermark and the delete
    modes the object supports (D107), ready to review in the spec editor.

Secrets never reach a spec, a job config, the repo or a log. Locally the connection is one JSON value in .env; in
AWS the Secrets Manager secret of the same name holds the same JSON, and the job config names only the secret
(job_bundle.salesforce_block). Running Salesforce extracts is LUMEN's (Bulk API in its 0.4.0); PRISM only reads
metadata.
"""

from __future__ import annotations

import re
from typing import Any

from prism.connectors.salesforce import FLOWS, PASSWORD_FLOW_RETIRES, SECRET_FIELDS, Credentials, \
    SalesforceAuthError, SalesforceError, SalesforceSession
from prism.connectors.salesforce.auth import DEMO_HOST
from prism.core import catalog, lifecycle, local_systems, onboard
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

def salesforce_system(settings: Settings, domain: str, system: str) -> SourceSystem:
    spec = catalog.load_domain(settings, domain)
    match = next((s for s in spec.source_systems if s.name == system), None)
    if match is None:
        raise catalog.NotFound(f"source system {domain}.{system} not found")
    if not match.method("salesforce"):
        raise SalesforceSourceError(f"{system} has no Salesforce method; add Salesforce to the system first")
    return match


def _ref(system: SourceSystem) -> str:
    return system.connection_ref_for("salesforce") or ""


def api_version(settings: Settings) -> str:
    return str(settings.salesforce.get("api_version") or DEFAULT_API_VERSION)


def saved_credentials(settings: Settings, system: SourceSystem) -> Credentials | None:
    value = local_systems.env_value(settings, _ref(system))[0]
    if not value:
        return None
    try:
        return Credentials.from_json(value)
    except SalesforceAuthError as exc:
        raise SalesforceSourceError(f"{_ref(system)} does not hold a Salesforce connection: {exc}") from exc


def _require(settings: Settings, system: SourceSystem) -> Credentials:
    creds = saved_credentials(settings, system)
    if creds is None:
        raise SalesforceSourceError(f"the connection for {system.name} is not set: add it on the source system's "
                                    f"Connection and objects tab, or set {_ref(system)} in .env")
    return creds


def session(settings: Settings, creds: Credentials) -> SalesforceSession:
    try:
        return SalesforceSession(creds, api_version=api_version(settings))
    except SalesforceAuthError as exc:
        raise SalesforceSourceError(str(exc)) from exc


def _flow_label(flow: str) -> str:
    return next((f["label"] for f in FLOWS if f["id"] == flow), flow)


def _warning(creds: Credentials | None) -> str | None:
    if creds and creds.flow == "password":
        return (f"The username-password flow retires for connected apps on {PASSWORD_FLOW_RETIRES} and newer orgs "
                "block it. Move to client credentials or JWT bearer on an external client app.")
    return None


def connection_view(settings: Settings, domain: str, system: str) -> dict[str, Any]:
    sys = salesforce_system(settings, domain, system)
    value, source = local_systems.env_value(settings, _ref(sys))
    creds: Credentials | None = None
    error = None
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
    }


def resolve_credentials(saved: Credentials | None, details: dict[str, Any]) -> Credentials:
    """Credentials from the form. A blank field keeps the saved value when the instance URL is unchanged (so
    changing the username does not mean typing the secret again); fields the chosen flow does not use are dropped,
    so an old password does not linger in the secret after a move to client credentials."""
    new = Credentials.from_dict({k: v for k, v in details.items() if v not in (None, "")})
    if saved and (not new.instance_url or new.instance_url == saved.instance_url):
        for name in ("instance_url", "client_id", "username", "private_key_file", "audience", "api_version",
                     *SECRET_FIELDS):
            if not getattr(new, name):
                setattr(new, name, getattr(saved, name))
    flow = next((f for f in FLOWS if f["id"] == new.flow), None)
    if flow is None:
        raise SalesforceSourceError(f"unknown sign-in flow {new.flow!r}")
    used = set(flow["needs"]) | {"instance_url", "api_version"}
    if new.flow == "password":
        used.add("security_token")
    if new.flow == "refresh_token":
        used.add("client_secret")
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


def save_connection(settings: Settings, domain: str, system: str, details: dict[str, Any] | None) -> dict[str, Any]:
    """Write the connection JSON to .env under the method's connection_ref. Nothing given clears it."""
    sys = salesforce_system(settings, domain, system)
    if not details:
        local_systems.write_env(settings, _ref(sys), None)
        return connection_view(settings, domain, system)
    creds = resolve_credentials(saved_credentials(settings, sys), details)
    from prism.core import app_log

    for secret in creds.secrets():
        app_log.register_secret(secret)
    local_systems.write_env(settings, _ref(sys), creds.to_json())
    return connection_view(settings, domain, system)


def use_demo_org(settings: Settings, domain: str, system: str) -> dict[str, Any]:
    """Point the system at the built-in demo org (no network), signing in with client credentials."""
    return save_connection(settings, domain, system, {"flow": "client_credentials", "instance_url": DEMO_HOST,
                                                      "client_id": "demo-consumer-key",
                                                      "client_secret": "demo-consumer-secret"})


def _test(settings: Settings, creds: Credentials) -> dict[str, Any]:
    try:
        s = session(settings, creds)
        token = s.token(renew=True)
        objects = [o for o in s.describe_global() if o.get("queryable")]
    except (SalesforceSourceError, SalesforceAuthError, SalesforceError) as exc:
        return {"ok": False, "message": str(exc), "objects": 0, "warning": _warning(creds)}
    return {"ok": True, "objects": len(objects), "instance_url": token.instance_url, "api_version": s.api_version,
            "message": f"Signed in with {_flow_label(creds.flow).lower()}: {len(objects)} queryable objects "
                       f"(API v{s.api_version})",
            "warning": _warning(creds)}


def test_connection(settings: Settings, domain: str, system: str,
                    details: dict[str, Any] | None = None) -> dict[str, Any]:
    """Sign in with the saved connection, or with unsaved form values, and count the queryable objects."""
    sys = salesforce_system(settings, domain, system)
    try:
        creds = resolve_credentials(saved_credentials(settings, sys), details) if details else _require(settings, sys)
    except SalesforceSourceError as exc:
        return {"ok": False, "message": str(exc), "objects": 0, "warning": None}
    return _test(settings, creds)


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


def _imported(settings: Settings, domain: str, system: str) -> tuple[dict[str, str], dict[str, dict]]:
    """sObject (lowercase) -> object name for published objects, and -> open draft for new objects."""
    from prism.core.spec_io import load_object_spec

    objects: dict[str, str] = {}
    for name, path in catalog._object_paths(settings, domain).items():
        src = load_object_spec(path).source
        if src.connector == "salesforce" and src.system == system:
            objects[src.sobject.lower()] = name
    drafts: dict[str, dict] = {}
    for d in lifecycle.list_drafts(settings, domain, open_only=True):
        src = (d.get("spec") or {}).get("source") or {}
        if src.get("connector") == "salesforce" and src.get("system") == system and d["object"] not in objects.values():
            drafts[str(src.get("sobject", "")).lower()] = d
    return objects, drafts


def list_objects(settings: Settings, domain: str, system: str) -> dict[str, Any]:
    """The org's queryable objects (change events left out), with record counts and what is in PRISM already."""
    sys = salesforce_system(settings, domain, system)
    creds = _require(settings, sys)
    s = session(settings, creds)
    objects, drafts = _imported(settings, domain, system)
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


def describe_object(settings: Settings, domain: str, system: str, sobject: str) -> dict[str, Any]:
    """The object's fields and what an import would draft from them, without drafting anything."""
    sys = salesforce_system(settings, domain, system)
    s = session(settings, _require(settings, sys))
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
                        api: str = "bulk_api", rows: int | None = None) -> dict[str, Any]:
    """A rule-based spec from the object's describe (D107, D110)."""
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
    if api == "appflow":  # a generated flow, daily; the editor changes the schedule and the rest (D111)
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
                       + (f", about {rows:,} records at import." if rows is not None else ".") + skipped,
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
        "base": {"enabled": False, "history": "scd1", "dedupe": "exact_duplicates", "description": None},
        "schema_change": "stop_and_flag",
        "tests": {"generated": list(GENERATED_TESTS), "business": []},
    }


def _object_name(sobject: str, taken: set[str]) -> str:
    stem = column_name(sobject)
    if stem not in taken:
        return stem
    n = 2
    while f"{stem}_{n}" in taken:
        n += 1
    return f"{stem}_{n}"


def import_objects(settings: Settings, domain: str, system: str, objects: list[dict[str, Any]], *,
                   publish: bool = False) -> dict[str, Any]:
    """Draft a spec per selected object ({"name": "Account", "api": "bulk_api"}); with publish, approve and publish.

    Objects already in PRISM are reported and left alone; an object with an open draft returns that draft. A
    Pub/Sub object must have a change event channel. An AppFlow object gets a generated flow that runs daily
    (D111). Nothing runs here: Bulk and Pub/Sub objects run in LUMEN, and an AppFlow object's Run now simulates
    its flow's output."""
    if not objects:
        raise SalesforceSourceError("select at least one object to import")
    dom = catalog.load_domain(settings, domain)
    sys = salesforce_system(settings, domain, system)
    s = session(settings, _require(settings, sys))
    in_prism, drafts = _imported(settings, domain, system)
    taken = set(catalog._object_paths(settings, domain)) | {d["object"] for d in
                                                            lifecycle.list_drafts(settings, domain, open_only=True)}
    results: list[dict[str, Any]] = []
    try:
        entries = {str(e["name"]): e for e in s.describe_global()}
        wanted = [str(o.get("name", "")) for o in objects]
        try:
            counts = s.record_counts([n for n in wanted if n in entries])
        except SalesforceError:
            counts = {}
        for item in objects:
            name, api = str(item.get("name", "")), str(item.get("api") or "bulk_api")
            entry: dict[str, Any] = {"name": name, "api": api}
            results.append(entry)
            if api not in ("bulk_api", "pubsub_api", "appflow"):
                entry.update(status="error", message="import as bulk_api, appflow or pubsub_api")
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
            obj = _object_name(name, taken)
            taken.add(obj)
            try:
                data = draft_from_describe(s.describe(name), domain=domain, system=system, obj=obj,
                                           owner=dom.owner, api=api, rows=counts.get(name))
            except SalesforceSourceError as exc:
                entry.update(status="error", message=str(exc))
                continue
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
