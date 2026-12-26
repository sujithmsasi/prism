"""REST API sources: the connection, and drafting an object from a curl command, a sample or the form (D176, D177).

The flow the UI drives:

    a source system with a REST API method -> its connection (address and sign-in), or the demo API
      -> paste a curl command (read as text, never run), paste a sample response, or fill in the form
      -> PRISM's own rules find the list of records, the fields, a likely key, the change time and paging hints
      -> Try it: a few small real calls prove the sign-in, the paging, the key and the date filter
      -> a draft, by rules or with AI, for the spec editor

Every setting is Checked, From the sample or Not known yet. Sign-in, paging, key and date filter must be checked by
Try it, or ticked by the person, before the draft can be approved.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import time
import urllib.parse
from collections.abc import Callable, Collection
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError

from prism.connectors.file_json.flatten import read_moment
from prism.connectors.rest_api import FLOWS, Connection, ConnectionInvalid, RestApiError, RestSession, SignInRefused
from prism.connectors.rest_api.client import DEFAULT_REQUESTS_PER_MINUTE
from prism.connectors.rest_api.connection import DEMO_URL, SECRET_FIELDS
from prism.connectors.rest_api.pages import Page, fetch_pages, find_records, window_value
from prism.core import catalog, json_onboard, json_path, lifecycle, local_systems, onboard, rest_curl, secret_store
from prism.core.config import Settings
from prism.core.spec import ObjectSpec, RestApiSource, SourceSystem

CONNECTOR = "rest_api"
MAX_SAMPLE_BYTES = 20 * 1024 * 1024
MAX_SAMPLES = 5
TRY_PAGES = 3
CHECKED, SAMPLE, UNKNOWN, FAILED = "checked", "sample", "unknown", "failed"
_sleep = time.sleep  # tests replace it


class RestSourceError(ValueError):
    """A connection or a setting that does not work; the message is safe to show."""


# The connection -----------------------------------------------------------------------------------------------

def rest_system(settings: Settings, domain: str, system: str) -> SourceSystem:
    match = next((s for s in catalog.load_domain(settings, domain).source_systems if s.name == system), None)
    if match is None:
        raise catalog.NotFound(f"source system {domain}.{system} not found")
    if match.method(CONNECTOR) is None:
        raise RestSourceError(f"{system} has no REST API method. Add REST API to the system first")
    return match


def _ref(system: SourceSystem) -> str:
    return system.connection_ref_for(CONNECTOR) or ""


def read_secret(settings: Settings, ref: str) -> tuple[str | None, str | None]:
    """(connection JSON, where it is kept): PRISM's encrypted store, then the environment or .env."""
    try:
        value = secret_store.get(settings, ref) if ref else None
    except secret_store.SecretStoreError as exc:
        raise RestSourceError(str(exc)) from exc
    return (value, "store") if value else local_systems.env_value(settings, ref) if ref else (None, None)


def _write_secret(settings: Settings, ref: str, value: str | None) -> None:
    try:
        secret_store.put(settings, ref, value)
    except secret_store.SecretStoreError as exc:
        raise RestSourceError(str(exc)) from exc
    if local_systems.env_file_value(settings, ref) is not None or os.environ.get(ref):
        local_systems.write_env(settings, ref, None)


def saved_connection(settings: Settings, system: SourceSystem) -> Connection | None:
    value = read_secret(settings, _ref(system))[0]
    if not value:
        return None
    try:
        return Connection.from_json(value).check()
    except ConnectionInvalid as exc:
        raise RestSourceError(f"{_ref(system)} does not hold a REST API connection: {exc}") from exc


def _require(settings: Settings, system: SourceSystem) -> Connection:
    found = saved_connection(settings, system)
    if found is None:
        raise RestSourceError(f"{system.name} has no REST API connection yet. Add it on the source system's REST API "
                              "connection tab")
    return found


def calls_a_minute(system: SourceSystem) -> int:
    method = system.method(CONNECTOR)
    return (method.requests_per_minute if method else None) or DEFAULT_REQUESTS_PER_MINUTE


def session(system: SourceSystem, connection: Connection, sleep: Callable[[float], None] | None = None
            ) -> RestSession:
    return RestSession(connection, requests_per_minute=calls_a_minute(system), sleep=sleep or _sleep)


def session_for(settings: Settings, spec: ObjectSpec, sleep: Callable[[float], None] | None = None) -> RestSession:
    system = rest_system(settings, spec.domain, spec.source.system)
    return session(system, _require(settings, system), sleep)


def is_demo(settings: Settings, spec: ObjectSpec) -> bool:
    try:
        found = saved_connection(settings, rest_system(settings, spec.domain, spec.source.system))
    except (RestSourceError, LookupError):
        return False
    return bool(found and found.is_demo)


def connection_view(settings: Settings, domain: str, system: str) -> dict[str, Any]:
    """The connection for the screen: never a secret, only whether each one is set."""
    from prism.connectors.rest_api.mock_api import DEMO_CURL

    sys = rest_system(settings, domain, system)
    found, source, error = None, None, None
    try:
        source = read_secret(settings, _ref(sys))[1]
        found = saved_connection(settings, sys)
    except RestSourceError as exc:
        error = str(exc)
    return {"system": sys.name, "connection_ref": _ref(sys), "configured": found is not None, "source": source,
            "error": error, "is_demo": bool(found and found.is_demo), "details": found.public() if found else None,
            "flows": FLOWS, "demo_url": DEMO_URL, "demo_curl": DEMO_CURL, "requests_per_minute": calls_a_minute(sys),
            "key_location": secret_store.key_location()}


def _from_form(saved: Connection | None, details: dict[str, Any]) -> Connection:
    """The form's values. A blank secret keeps the saved one, only while the server and the sign-in are the same:
    a saved key must never go to a new address."""
    new = Connection.from_dict(details)
    if saved and new.base_url.strip().rstrip("/") == "":
        new.base_url = saved.base_url
    try:
        same = saved is not None and saved.flow == new.flow and Connection(new.base_url).check().origin == saved.origin
        if same and saved is not None:
            if new.flow == "oauth_client_credentials" and new.auth.get("token_url") and \
                    new.auth["token_url"].strip().rstrip("/") != saved.auth.get("token_url"):
                same = False
        if same and saved is not None:
            for name in (*SECRET_FIELDS,):
                if not new.auth.get(name) and saved.auth.get(name):
                    new.auth[name] = saved.auth[name]
        return new.check()
    except ConnectionInvalid as exc:
        raise RestSourceError(str(exc)) from exc


def save_connection(settings: Settings, domain: str, system: str, details: dict[str, Any] | None,
                    requests_per_minute: int | None = None) -> dict[str, Any]:
    """Keep the connection encrypted under the method's connection_ref. No details clears it."""
    from prism.core import app_log, system_methods

    sys = rest_system(settings, domain, system)
    if details:
        new = _from_form(saved_connection_or_none(settings, sys), details)
        for secret in new.secrets():
            app_log.register_secret(secret)
        _write_secret(settings, _ref(sys), new.to_json())
    else:
        _write_secret(settings, _ref(sys), None)
    if requests_per_minute is not None and requests_per_minute != calls_a_minute(sys):
        try:
            method = sys.method(CONNECTOR).model_validate({**sys.method(CONNECTOR).model_dump(),
                                                           "requests_per_minute": requests_per_minute})
        except ValidationError as exc:
            raise RestSourceError("calls a minute is a whole number from 1 to 6000") from exc
        system_methods._replace_method(settings, domain, system, method)
    return connection_view(settings, domain, system)


def saved_connection_or_none(settings: Settings, system: SourceSystem) -> Connection | None:
    """The saved connection, or None when it is missing or broken: saving again must always be possible."""
    try:
        return saved_connection(settings, system)
    except RestSourceError:
        return None


def use_demo(settings: Settings, domain: str, system: str) -> dict[str, Any]:
    from prism.connectors.rest_api.mock_api import DEMO_CONNECTION

    return save_connection(settings, domain, system, DEMO_CONNECTION)


def test_connection(settings: Settings, domain: str, system: str, details: dict[str, Any] | None = None,
                    path: str = "") -> dict[str, Any]:
    """Sign in with the saved connection or the form's values. Only OAuth can be tested without a path; the other
    sign-ins are proved by reading a page (Try it)."""
    sys = rest_system(settings, domain, system)
    try:
        conn = _from_form(saved_connection_or_none(settings, sys), details) if details else _require(settings, sys)
        s = session(sys, conn)
        if conn.flow == "oauth_client_credentials":
            s.token()
        if path:
            s.call("GET", s.url_for(path if path.startswith("/") else f"/{path}"))
            return {"ok": True, "message": f"{conn.host} accepted the sign-in and answered {path}"}
        if conn.flow == "oauth_client_credentials":
            return {"ok": True, "message": "The token address gave PRISM a token"}
        return {"ok": True, "message": "The details are complete. Give a path to test them, or use Try it on New "
                                       "object"}
    except (RestSourceError, ConnectionInvalid, RestApiError) as exc:
        return {"ok": False, "message": str(exc)[:1].upper() + str(exc)[1:]}


# A pasted curl command -----------------------------------------------------------------------------------------

def from_curl(settings: Settings, domain: str, system: str, text: str) -> dict[str, Any]:
    """Fill in the form from a curl command. Its key goes straight to the encrypted store, unless the system already
    has a connection to another server or another sign-in: that one is kept."""
    sys = rest_system(settings, domain, system)
    try:
        found = rest_curl.read(text)
    except rest_curl.CurlError as exc:
        raise RestSourceError(str(exc)) from exc
    notes = list(found.notes)
    before = saved_connection_or_none(settings, sys)
    new, saved = found.connection, False
    same = before is not None and before.origin == new.origin
    if found.hidden:  # the text PRISM showed after the first read: its key is saved already, or lost
        if not same or before.flow == "none":
            raise RestSourceError("the key in this command is hidden. Paste the command again with its real key")
        if before.flow != new.flow:
            notes.append(f"PRISM kept the sign-in saved for {system}.")
    elif before is None or (before.is_demo and not same):
        save_connection(settings, domain, system, json.loads(new.to_json()))
        saved = True
    elif not same:
        notes.append(f"{system} already has a connection to {before.host}, so PRISM kept it. To use "
                     f"{new.host}, change the connection or add another source system.")
    elif new.flow != "none" and before.flow in ("none", new.flow):
        # Only the sign-in is new. The address can have a path of its own, and a certificate file.
        merged = Connection(before.base_url, new.flow, dict(new.auth), before.ca_bundle)
        if merged.to_json() != before.to_json():
            save_connection(settings, domain, system, json.loads(merged.to_json()))
            saved = True
    elif new.flow != "none":
        notes.append(f"PRISM kept the sign-in saved for {system} and did not use the one in the command.")
    prefix = urllib.parse.urlparse(before.base_url).path.rstrip("/") if before is not None and same else ""
    if prefix:  # the saved address already has the first part of the path
        path = found.request["path"]
        if path.startswith(prefix + "/"):
            found.request["path"] = path[len(prefix):]
        else:
            notes.append(f"The saved address is {before.base_url}, and this call is not under it. Check the path "
                         "and the address.")
    source = {"request": found.request, "paging": found.paging, "window": found.window,
              "extract": "incremental" if found.window else "full"}
    if (found.window or {}).get("kind") == "changed_since" and (found.paging or {}).get("style") in (
            "page_number", "offset"):
        source["recheck"] = {"every": "weekly", "days": 30}  # page numbers can skip a record that moved
    return {"clean": found.clean, "notes": notes, "connection_saved": saved, "source": source,
            "connection": connection_view(settings, domain, system)}


# A sample response ---------------------------------------------------------------------------------------------

_UPDATED = re.compile(r"(updat|modif|chang)", re.I)
_TOTAL = {"total", "totalcount", "totalrecords", "totalresults", "totalitems", "totalelements", "odatacount"}
_PAGE_OR_TOTAL = {"count", "recordcount"}  # often how many are on this page only
_MORE = {"hasmore", "hasnext", "hasnextpage", "more", "moreresults", "morerecords"}
_DELETED_VALUES = {"deleted", "removed"}


def _squash(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _lists(value: Any, at: tuple[str, ...] = (), depth: int = 0) -> list[tuple[tuple[str, ...], list[Any]]]:
    if isinstance(value, list):
        return [(at, value)] if value and all(isinstance(r, dict) for r in value) else []
    if not isinstance(value, dict) or depth > 4:
        return []
    return [found for name, v in value.items() for found in _lists(v, (*at, str(name)), depth + 1)]


def find_records_path(body: Any) -> str:
    """The path of the longest list of records; the one nearest the top when two are as long."""
    found = _lists(body)
    if found:
        return json_path.format_path(max(found, key=lambda f: (len(f[1]), -len(f[0])))[0])
    if isinstance(body, dict) and not any(isinstance(v, list) and not v for v in body.values()):
        return "$"
    raise RestSourceError("this sample has no records in it. Paste an answer with at least one record")


def _envelope(body: Any, records_path: str) -> dict[tuple[str, ...], Any]:
    """The fields around the list of records: totals, cursors, links."""
    if records_path == "$" or not isinstance(body, dict):
        return {}
    inside = json_path.parse_path(records_path)
    return {p: v for p, v in json_path.leaf_paths(body) if p[:len(inside)] != inside}


def paging_hints(body: Any, records_path: str, asked: dict[str, Any] | None = None) -> dict[str, Any]:
    """{"paging": ..., "total_path": ..., "why": ...} from one answer and the paging a curl command showed."""
    asked = dict(asked or {})
    around = _envelope(body, records_path)
    out: dict[str, Any] = {"paging": None, "total_path": None, "why": None}
    try:
        here = len(find_records(body, records_path))
    except RestApiError:
        here = 0
    link = cursor = more = None
    for parts, value in around.items():
        name, path = _squash(parts[-1]), json_path.format_path(parts)
        text = json_path.to_text(value)
        if name in _TOTAL | _PAGE_OR_TOTAL and re.fullmatch(r"\d{1,15}", text) and (
                name not in _PAGE_OR_TOTAL or int(text) > here):
            out["total_path"] = out["total_path"] or path
        if name in _MORE:
            more = more or path
        inside_links = any(_squash(p) in ("links", "link", "paging", "pagination") for p in parts[:-1])
        if "next" in name or (inside_links and name == "after"):
            if re.match(r"[a-z]+://|/", text) or (name.endswith(("link", "url", "href")) or (
                    inside_links and name == "next" and not text)):
                link = link or path
            elif not (text and re.fullmatch(r"\d{1,6}", text) and "page" in name):
                cursor = cursor or path
        elif name == "cursor":
            cursor = cursor or path
    size = {k: asked[k] for k in ("size_param", "size") if asked.get(k)}
    if link:
        out.update(paging={"style": "next_link", "next_path": link, **size}, why=f"The answer has a next link at {link}.")
    elif cursor and asked.get("style") == "cursor" and asked.get("param"):
        out.update(paging={**asked, "next_path": cursor}, why=f"The call has {asked['param']} and the answer has "
                                                              f"{cursor}.")
    elif asked.get("style") in ("page_number", "offset"):
        out.update(paging={**asked, **({"more_path": more} if more else {})},
                   why=f"The call has {asked['param']}.")
    elif cursor:
        out.update(paging={"style": "cursor", "next_path": cursor, **size},
                   why=f"The answer has a next cursor at {cursor}. PRISM does not know which parameter takes it.")
    elif size:
        out["paging"] = {"style": "none", **size}
    return out


def _time_like(path: tuple[str, ...]) -> bool:
    return bool(re.search(r"(at|time|date|on|timestamp|stamp|updated|created|modified|changed)$", _squash(path[-1])))


def flatten(records: list[dict[str, Any]], zone: str = "UTC", lists: Collection[str] = ()
            ) -> tuple[list[str], list[list[str]], list[str]]:
    """(paths, rows of raw text, times without a zone). A path every record leaves empty is kept as a text column.
    `lists` are the lists the records hold: one is a single column with its JSON text, also where a record has just
    the one item and no list around it."""
    whole = {json_path.parse_path(p) for p in lists}
    paths: dict[tuple[str, ...], None] = {}
    for r in records:
        for parts, _ in json_path.leaf_paths(r):
            paths.setdefault(next((parts[:n] for n in range(1, len(parts)) if parts[:n] in whole), parts), None)
    # An object that is empty or null in one record and filled in another is read by its inner fields only.
    parents = {p[:n] for p in paths for n in range(1, len(p))}
    keep = [p for p in paths if p not in parents]
    columns: list[list[str]] = []
    naive: list[str] = []
    for parts in keep:
        texts, no_zone = json_onboard.zoned_texts([json_path.to_text(json_path.get(r, parts)) for r in records],
                                                  _time_like(parts), zone)
        if no_zone:
            naive.append(json_path.format_path(parts))
        columns.append(texts)
    return [json_path.format_path(p) for p in keep], [list(row) for row in zip(*columns)] if columns else [], naive


def _save_flat(settings: Settings, name: str, headers: list[str], rows: list[list[str]]) -> dict[str, Any]:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(headers)
    w.writerows(rows)
    return onboard.save_sample(settings, f"{name}.csv", buf.getvalue().encode("utf-8"))


def column_names(profile: dict[str, Any]) -> dict[str, str]:
    """Path -> the column name the draft gives it (the same rule as onboard.draft_from_profile)."""
    draft = onboard.draft_from_profile(profile, domain="d", system="s", obj="o", owner="", zones=False)
    return {c["source"]: c["name"] for c in draft["columns"]}


def _clean_source(source: dict[str, Any] | None) -> dict[str, Any]:
    """The form's settings with blanks dropped, at every level."""
    def clean(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: c for k, x in v.items() if (c := clean(x)) not in (None, "", {}) or k in ("params", "headers")}
        return v.strip() if isinstance(v, str) else v

    return clean(dict(source or {}))


def sample_name(source: dict[str, Any]) -> str:
    path = str((source.get("request") or {}).get("path") or "")
    word = next((w for w in reversed(path.split("/")) if w and not re.fullmatch(r"v?\d+(\.\d+)*", w)), "records")
    return onboard.snake_case(re.sub(r"\.json$", "", word))[:60] or "records"


def describe(settings: Settings, bodies: list[Any], source: dict[str, Any] | None = None) -> dict[str, Any]:
    """Profile one or more answers and fill in what they show. Settings the person already gave are kept."""
    src = _clean_source(source)
    response = dict(src.get("response") or {})
    given = response.get("records_path")
    records_path = given if given and given != "$" else find_records_path(bodies[0])
    records: list[dict[str, Any]] = []
    for body in bodies:
        try:
            records += find_records(body, records_path)
        except RestApiError as exc:
            raise RestSourceError(str(exc)) from exc
    if not records:
        raise RestSourceError("this sample has no records in it. Paste an answer with at least one record")
    zone = src.get("time_zone") or "UTC"
    different = list({json_path.dumps(one): one for one in records}.values())  # two samples may hold the same record
    in_lists = [one["path"] for one in json_onboard.record_lists(different, [], zone=zone)["lists"]
                if not json_path.split_item_path(one["path"])[0]]
    headers, rows, naive = flatten(records, zone, in_lists)
    seen, once = set(), []
    for row in rows:
        if tuple(row) not in seen:
            seen.add(tuple(row))
            once.append(row)
    sample = _save_flat(settings, sample_name(src), headers, once)
    _records_path(settings, sample["id"]).write_text(json_path.dumps(different, in_order=True), encoding="utf-8")
    profile = onboard.profile_sample(settings, sample["id"])
    if set(in_lists) & set(profile["candidate_key"]):
        profile["candidate_key"] = []  # a list names no record, so the person picks
    names = column_names(profile)
    found = _sample_lists(settings, sample["id"], [names[p] for p in profile["candidate_key"]], None, zone)
    types = {c["header"]: c["type"] for c in profile["columns"]}

    hints = paging_hints(bodies[0], records_path, src.get("paging"))
    paging = src.get("paging") or {}
    if paging.get("style") in (None, "", "none") or (paging.get("style") == "cursor" and not paging.get("next_path")
                                                     and not paging.get("next_header")):
        paging = hints["paging"] or paging or {"style": "none"}
    response.update(records_path=records_path)
    if hints["total_path"] and not response.get("total_path"):
        response["total_path"] = hints["total_path"]
    out = {**src, "response": response, "paging": {"style": "none", **paging}}

    changed = next((names[h] for h in names if types[h] == "timestamp" and _UPDATED.search(names[h])), None)
    window = out.get("window")
    if out.get("extract") == "incremental" and window and window.get("kind") != "date_range" and changed:
        out.setdefault("watermark_column", changed)
    if "deletes" not in out:
        flag = _deleted_flag(profile)
        if flag:
            out.update(deletes="flag", deleted_when=flag)
    return {"sample_id": sample["id"], "profile": profile, "source": out, "columns": names,
            "change_column": changed, "naive_times": [*naive, *found["naive_times"]],
            "lists": found["lists"], "child_tables": found["child_tables"], "paging_why": hints["why"], "records": len(records)}


def _deleted_flag(profile: dict[str, Any]) -> dict[str, str] | None:
    for c in profile["columns"]:
        name = _squash(json_path.parse_path(c["header"])[-1])
        if c["type"] == "boolean" and name in ("deleted", "isdeleted", "removed", "isremoved"):
            return {"path": c["header"], "equals": "true"}
        found = next((e for e in c["examples"] if c["distinct"] <= 10 and str(e).lower() in _DELETED_VALUES), None)
        if found and "status" in name:
            return {"path": c["header"], "equals": found}
    return None


# What is known -------------------------------------------------------------------------------------------------

LABELS = {"sign_in": "Sign-in", "records": "Records", "paging": "Paging", "key": "Key", "date_filter": "Date filter",
          "deletes": "Deleted records", "time_zone": "Time zone"}
MUST_CHECK = ("sign_in", "paging", "key", "date_filter")
QUESTIONS = {
    "sign_in": "How do we sign in: an API key, a client id and secret, or a user name and password? Is there a "
               "service account?",
    "paging": "How do we ask for the next page, and what is the biggest page size?",
    "key": "Which field is the unique id of a record?",
    "date_filter": "Can we ask only for records changed since a time? What are the parameter names? If not, can we "
                   "filter by a business date?",
    "deletes": "How do deleted records show: a status or flag, or do they just disappear?",
    "time_zone": "Which time zone are the times in?",
}


def _fingerprint(item: str, source: dict[str, Any], key_paths: list[str], columns: dict[str, str],
                 connection: Connection | None) -> str:
    """What one check covers: the settings, and the server and sign-in it was made with. A later change to either makes
    the check out of date. columns is column name -> path, so a renamed column is still the same one. A new key for
    the same sign-in is left out on purpose: when it is wrong, the next call says so."""
    model = RestApiSource.model_validate({**source, "system": "s", "connector": CONNECTOR}).model_dump(mode="json")
    window = dict(model["window"] or {})
    window["date_column"] = columns.get(window.get("date_column") or "")
    parts = {"sign_in": [model["request"]["path"]], "paging": [model["request"], model["response"], model["paging"]],
             "key": [sorted(key_paths)],
             "date_filter": [model["request"], window, model["extract"], model["time_zone"],
                             columns.get(model["watermark_column"] or "")]}
    server = connection.public() if connection else None
    return hashlib.sha256(json.dumps([server, parts.get(item, [])], sort_keys=True).encode()).hexdigest()[:16]


def _setting(item: str, status: str, note: str) -> dict[str, Any]:
    return {"id": item, "label": LABELS[item], "status": status, "note": note,
            "question": QUESTIONS[item] if status == UNKNOWN else None}


def what_we_know(found: dict[str, Any], *, connected: bool) -> list[dict[str, Any]]:
    """Each setting before Try it: seen in the sample or the call, or not known yet."""
    src, profile = found["source"], found["profile"]
    paging = src.get("paging") or {}
    out = [_setting("sign_in", SAMPLE if connected else UNKNOWN,
                    "Saved on the connection. Try it proves it works." if connected else
                    "There is no connection yet.")]
    if paging.get("style") in (None, "none"):
        out.append(_setting("paging", UNKNOWN, "The sample shows no sign of paging. PRISM would read one page only."))
    elif paging["style"] == "cursor" and not paging.get("param"):
        out.append(_setting("paging", UNKNOWN, found.get("paging_why") or ""))
    else:
        out.append(_setting("paging", SAMPLE, found.get("paging_why") or "Taken from the form."))
    key = profile["candidate_key"]
    out.append(_setting("key", SAMPLE, f"{', '.join(key)} is filled and different in all {profile['rows']} records of "
                                       "the sample."))
    window = src.get("window")
    if src.get("extract") == "incremental" and window:
        out.append(_setting("date_filter", SAMPLE, f"The call uses {window.get('from_param')}"
                            + (f" and {window['to_param']}." if window.get("to_param") else ".")))
    else:
        time_field = found.get("change_column")
        out.append(_setting("date_filter", UNKNOWN, "PRISM would read everything on every run."
                            + (f" The records have {time_field}, so the API may be able to filter on it."
                               if time_field else "")))
    if src.get("deletes") == "flag" and src.get("deleted_when"):
        when = src["deleted_when"]
        out.append(_setting("deletes", SAMPLE, f"{when['path']} is {when['equals']} on a deleted record."))
    elif src.get("deletes") == "full_compare":
        out.append(_setting("deletes", SAMPLE, "Chosen in the form."))
    else:
        out.append(_setting("deletes", UNKNOWN, "The sample shows no deleted record. PRISM would not track deletes."))
    if found.get("naive_times"):
        zone = src.get("time_zone") or "UTC"
        out.append(_setting("time_zone", UNKNOWN if zone == "UTC" else SAMPLE,
                            f"{', '.join(found['naive_times'][:3])} has no time zone. PRISM reads it as {zone}."))
    return out


def _answer(settings: Settings, domain: str, system: str, found: dict[str, Any], known: list[dict[str, Any]],
            **more: Any) -> dict[str, Any]:
    questions = [k["question"] for k in known if k["question"]]
    name = sample_name(found["source"])
    return {"sample_id": found["sample_id"], "profile": found["profile"], "source": found["source"],
            "columns": found["columns"], "lists": found["lists"], "child_tables": found["child_tables"], "settings": known, "records": found["records"],
            "questions": questions, "object": name if name.startswith(f"{system}_") else f"{system}_{name}",
            "calls": 0, "ok": True, "message": None, **more}


def from_sample(settings: Settings, domain: str, system: str, texts: list[str],
                source: dict[str, Any] | None = None) -> dict[str, Any]:
    """Profile pasted or uploaded answers. No call is made."""
    sys = rest_system(settings, domain, system)
    texts = [t for t in texts if t and t.strip()]
    if not texts:
        raise RestSourceError("paste a sample answer first")
    if len(texts) > MAX_SAMPLES:
        raise RestSourceError(f"give at most {MAX_SAMPLES} samples")
    if sum(len(t) for t in texts) > MAX_SAMPLE_BYTES:
        raise RestSourceError("the sample is larger than 20 MB. One or two pages are enough")
    bodies = []
    for n, text in enumerate(texts, start=1):
        try:
            bodies.append(json_path.loads(text))
        except (ValueError, RecursionError) as exc:
            which = f"Sample {n}" if len(texts) > 1 else "The sample"
            raise RestSourceError(f"{which} is not complete JSON. Copy the whole answer again") from exc
    found = describe(settings, bodies, source)
    known = what_we_know(found, connected=saved_connection_or_none(settings, sys) is not None)
    _keep_checks(settings, found["sample_id"], known, {})
    return _answer(settings, domain, system, found, known)


# Try it --------------------------------------------------------------------------------------------------------

def _model(source: dict[str, Any], system: str) -> RestApiSource:
    data = {k: v for k, v in source.items() if k in RestApiSource.model_fields and v is not None}
    try:
        return RestApiSource.model_validate({**data, "system": system, "connector": CONNECTOR})
    except ValidationError as exc:
        raise RestSourceError(friendly_errors(exc)) from exc


def friendly_errors(exc: ValidationError) -> str:
    out = []
    for e in exc.errors():
        loc = ".".join(str(x) for x in e.get("loc", ()) if x not in (CONNECTOR, "source"))
        msg = e["msg"].removeprefix("Value error, ")
        msg = "is needed" if e["type"] == "missing" else msg
        out.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(dict.fromkeys(out))


def _testable(source: dict[str, Any]) -> dict[str, Any]:
    """The settings a call can be made with: a cursor whose parameter is not known yet reads one page."""
    paging = source.get("paging") or {}
    if paging.get("style") == "cursor" and not paging.get("param"):
        return {**source, "paging": {"style": "none", **{k: paging[k] for k in ("size_param", "size") if k in paging}}}
    return source


def _read_again(page: Page, src: RestApiSource) -> Page:
    """The same answer, read with the settings it filled in."""
    body = json_path.loads(page.body)
    total = json_path.to_text(json_path.get(body, src.response.total_path)) if src.response.total_path else ""
    return Page(page.number, page.body, find_records(body, src.response.records_path),
                int(total) if total.isdigit() else None, page.path)


def _some_pages(s: RestSession, src: RestApiSource, window: dict[str, Any] | None, count: int) -> list[Page]:
    pages: list[Page] = []
    for page in fetch_pages(s, src, window):
        pages.append(page)
        if len(pages) >= count:
            break
    return pages


def _recent(src: RestApiSource) -> dict[str, Any] | None:
    """A 30-day window, for an API that refuses a call without its date filter."""
    from prism.core.rest_pull import Window

    if src.window is None:
        return None
    now = datetime.now(ZoneInfo(src.time_zone))
    lo, hi = now - timedelta(days=30), now
    shell = type("S", (), {"source": src})
    if src.window.kind == "date_range":
        return Window(lo.date(), hi.date()).params(shell)
    return Window(lo, hi).params(shell)


def _key_paths(found: dict[str, Any], key: list[str] | None) -> list[str]:
    by_name = {n: p for p, n in found["columns"].items()}
    return [by_name[k] for k in key or [] if k in by_name] or list(found["profile"]["candidate_key"])


def try_it(settings: Settings, domain: str, system: str, source: dict[str, Any],
           key: list[str] | None = None, sample_id: str | None = None) -> dict[str, Any]:
    """Prove the settings with a few small calls. A call that fails is an answer too: which setting, and why.
    sample_id is the answer the page shows already: when the API cannot be read now, its old checks no longer count."""
    sys = rest_system(settings, domain, system)
    asked = _clean_source(source)
    src = _model(_testable(asked), system)
    s = session(sys, _require(settings, sys))
    window = None
    try:
        try:
            pages = _some_pages(s, src, None, 1)
        except RestApiError as exc:
            if exc.status not in (400, 422) or src.window is None:
                raise
            window = _recent(src)
            pages = _some_pages(s, src, window, 1)
    except (RestApiError, ConnectionInvalid) as exc:
        refused = isinstance(exc, SignInRefused)
        text = str(exc)[:1].upper() + str(exc)[1:]
        status = getattr(exc, "status", None)
        failed = [_setting("records", FAILED, text) if status == 200 and not refused else
                  {**_setting("sign_in", FAILED if refused or status is None else UNKNOWN, text), "question": None}]
        if sample_id:
            _keep_checks(settings, sample_id, failed, {})
        return {"ok": False, "message": text, "settings": failed, "calls": s.calls, "questions": [], "source": asked,
                "sample_id": None, "profile": None, "columns": {}, "lists": [], "child_tables": [], "records": 0,
                "object": None}
    first = pages[0]
    if first.records:
        # The first answer fills in what is still blank (where the records are, the paging), so one Try it is enough.
        asked = describe(settings, [json_path.loads(first.body)], asked)["source"]
        src = _model(_testable(asked), system)
        first = _read_again(first, src)
    if not first.records:
        raise RestSourceError("the API answered, but sent no records. Try other fixed parameters")
    problem = None
    more: list[Page] = []
    if src.paging.style != "none":
        try:
            more = _some_pages(s, src, window, TRY_PAGES)[1:]
        except RestApiError as exc:
            problem = str(exc)
    bodies = [json_path.loads(p.body) for p in (first, *more)]
    found = describe(settings, bodies, asked)
    paths = _key_paths(found, key)
    known = {k["id"]: k for k in what_we_know(found, connected=True)}
    known["sign_in"] = _setting("sign_in", CHECKED, f"{s.connection.host} accepted the sign-in and sent "
                                                    f"{len(first.records)} records.")
    keys = [[tuple(json_path.to_text(json_path.get(r, p)) for p in paths) for r in page.records]
            for page in (first, *more)]
    known["paging"] = _check_paging(src, first, more, problem, found)
    known["key"] = _check_key(paths, keys)
    known["date_filter"] = _check_filter(s, src, found, first, known["date_filter"])
    listed = list(known.values())
    prints = {}
    for item in MUST_CHECK:
        if known[item]["status"] == CHECKED:
            prints[item] = _fingerprint(item, src.model_dump(mode="json"), paths,
                                        {n: p for p, n in found["columns"].items()}, s.connection)
    _keep_checks(settings, found["sample_id"], listed, prints)
    ok = not any(k["status"] == FAILED for k in listed)
    return _answer(settings, domain, system, found, listed, calls=s.calls, ok=ok,
                   message=None if ok else "Some checks did not pass. Fix those settings, then try again.")


def _check_paging(src: RestApiSource, first: Page, more: list[Page], problem: str | None, found: dict[str, Any]
                  ) -> dict[str, Any]:
    if problem:
        return _setting("paging", FAILED, problem[:1].upper() + problem[1:])
    if src.paging.style == "none":
        if first.total is not None and first.total <= len(first.records):
            return _setting("paging", SAMPLE, f"The API says it has {first.total} records, and this page holds "
                                              f"{len(first.records)}. Check that the number is not for one page only.")
        if (found["source"].get("paging") or {}).get("style") == "cursor":
            return _setting("paging", UNKNOWN, found.get("paging_why") or "")
        return _setting("paging", UNKNOWN, f"PRISM reads one page of {len(first.records)} records only.")
    if not any(p.records for p in more):
        return _setting("paging", UNKNOWN, "There was only one page of records, so paging was not tested.")
    seen = {json_path.dumps(r) for r in first.records}
    later = [json_path.dumps(r) in seen for p in more for r in p.records]
    if sum(later) * 2 > len(later):
        return _setting("paging", FAILED, "The next page has mostly the same records. Check the paging settings.")
    return _setting("paging", CHECKED, f"The next page has different records. PRISM read {len(more) + 1} pages.")


def _check_key(paths: list[str], pages: list[list[tuple]]) -> dict[str, Any]:
    keys = [k for page in pages for k in page]
    names = ", ".join(paths)
    if any(not all(k) for k in keys):
        return _setting("key", FAILED, f"{names} is blank on some records. Pick another key.")
    within = max((len(p) - len(set(p)) for p in pages), default=0)
    if within or len(set(keys)) < len(keys) * 0.9:
        return _setting("key", FAILED, f"{names} is the same on more than one record. Pick another key.")
    if len(keys) < 2:
        return _setting("key", UNKNOWN, "One record is not enough to test the key.")
    return _setting("key", CHECKED, f"{names} is filled and different on all {len(set(keys))} records read.")


def _check_filter(s: RestSession, src: RestApiSource, found: dict[str, Any], first: Page,
                  before: dict[str, Any]) -> dict[str, Any]:
    """Ask for a short range taken from the records themselves. An API that does not know the parameter often
    ignores it and sends everything: only the dates that come back show that."""
    if src.window is None:
        return before
    w = src.window
    by_name = {n: p for p, n in found["columns"].items()}
    column = w.date_column if w.kind == "date_range" else src.watermark_column or found["change_column"]
    path = by_name.get(column or "")
    if path is None:
        what = "Pick the date column the filter works on" if w.kind == "date_range" else \
            "Pick the column with the last changed time"
        return _setting("date_filter", UNKNOWN, f"{what}, so PRISM can check the answer.")

    def moment(record: dict[str, Any]) -> datetime | None:
        text = json_path.to_text(json_path.get(record, path))
        if re.fullmatch(r"\d{4}-\d\d-\d\d", text):
            text += "T00:00:00"
        return read_moment(text, src.time_zone)

    times = sorted({m for r in first.records if (m := moment(r)) is not None})
    if len(times) < 3:
        return _setting("date_filter", UNKNOWN, f"The first page has too few different values of {column} to test "
                                                "the filter.")
    lo, hi = times[len(times) // 3], times[(2 * len(times)) // 3]
    zone = ZoneInfo(src.time_zone)
    by_day = w.format == "date" or ("%" in w.format and "%H" not in w.format)
    params = {w.from_param: window_value(lo, w.format, src.time_zone)}
    if w.to_param:
        params[w.to_param] = window_value(hi, w.format, src.time_zone)
    shown = " and ".join(f"{k}={v}" for k, v in params.items())
    try:
        page = _some_pages(s, src, params, 1)[0]
    except RestApiError as exc:
        return _setting("date_filter", FAILED, f"With {shown}, {exc}")
    got = [m for r in page.records if (m := moment(r)) is not None]
    if not got:
        return _setting("date_filter", FAILED, f"With {shown} the API sent no records, though there are some in that "
                                               "range. Check the names and the time format.")
    slack = timedelta(seconds=1)

    def outside(m: datetime) -> bool:
        if by_day:
            d = m.astimezone(zone).date()
            return d < lo.astimezone(zone).date() or (bool(w.to_param) and d > hi.astimezone(zone).date())
        return m < lo - slack or (bool(w.to_param) and m > hi + slack)

    if any(outside(m) for m in got):
        return _setting("date_filter", FAILED, f"With {shown} the API still sent records outside that range. It may "
                                               "not know these parameters, or it filters on another field.")
    return _setting("date_filter", CHECKED, f"With {shown} the API sent {len(page.records)} records, all inside the "
                                            "range.")


# Checks kept with the sample, so the draft carries what PRISM itself saw --------------------------------------

def _checks_path(settings: Settings, sample_id: str):
    onboard.get_sample(settings, sample_id)  # a known sample only
    return onboard._samples_dir(settings) / sample_id / "rest_checks.json"


def _records_path(settings: Settings, sample_id: str):
    return _checks_path(settings, sample_id).with_name("rest_records.json")


def _sample_lists(settings: Settings, sample_id: str, key: list[str], lists: dict[str, str] | None, zone: str
           ) -> dict[str, Any]:
    """What becomes of each list in the records of a sample, and the tables they give (D179)."""
    try:
        path = _records_path(settings, sample_id)
        ZoneInfo(zone)
    except LookupError as exc:
        if isinstance(exc, ZoneInfoNotFoundError):
            raise RestSourceError(f"{zone!r} is not a time zone name. Use one such as UTC or Asia/Kolkata") from exc
        raise catalog.NotFound(str(exc)) from exc
    except ValueError as exc:
        raise RestSourceError(f"{zone!r} is not a time zone name. Use one such as UTC or Asia/Kolkata") from exc
    records = json_path.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    return json_onboard.record_lists(records, key, lists, zone)


def choose_lists(settings: Settings, domain: str, system: str, sample_id: str, lists: dict[str, str],
                 key: list[str] | None = None, time_zone: str | None = None) -> dict[str, Any]:
    """The lists of a sample with the choice made for each. No call is made."""
    rest_system(settings, domain, system)
    if not key:
        profile = catalog.profile_sample(settings, sample_id)
        names = column_names(profile)
        key = [names[p] for p in profile["candidate_key"]]
    found = _sample_lists(settings, sample_id, key, lists, time_zone or "UTC")
    return {"lists": found["lists"], "child_tables": found["child_tables"]}


def draft_lists(settings: Settings, draft: dict[str, Any]) -> dict[str, Any]:
    """Every list in the object's newest pull, else in its sample, each with the table it would give, for the spec
    editor (D179)."""
    from prism.core import rest_pull

    source, every = draft["spec"].get("source") or {}, {json_onboard.ANY_LIST: json_onboard.TABLE}
    key, zone = draft["spec"].get("key") or [], source.get("time_zone") or "UTC"
    try:
        spec = ObjectSpec.model_validate(draft["spec"])
    except ValidationError:
        spec = None  # a draft with a mistake in it can still use its sample
    try:
        records = rest_pull.newest_records(settings, spec, json_onboard.ROWS) if spec else []
    except RestApiError:
        records = []  # the draft now reads the records from another place than the landed pages have them
    if records:
        name, found = "the newest pulls", json_onboard.record_lists(records, key, every, zone)
    else:
        try:
            name, found = "the sample", _sample_lists(settings, draft.get("sample_id") or "", key, every, zone)
        except (LookupError, RestSourceError) as exc:
            raise lifecycle.LifecycleError("There is no pull and no sample to read with these settings. Check them, "
                                           "or run the object first") from exc
    tables = {t["path"]: t for t in json_onboard.child_table_specs(found)}
    return {"file": name, "lists": [{**one, "table": tables[one["path"]]} for one in found["lists"]
                                    if one["path"] in tables]}


def _keep_checks(settings: Settings, sample_id: str, known: list[dict[str, Any]], prints: dict[str, str]) -> None:
    _checks_path(settings, sample_id).write_text(json.dumps({"settings": known, "fingerprints": prints}, indent=2),
                                                 encoding="utf-8")


def _read_checks(settings: Settings, sample_id: str) -> dict[str, Any]:
    path = _checks_path(settings, sample_id)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"settings": [], "fingerprints": {}}


def open_items(settings: Settings, draft: dict[str, Any], spec: ObjectSpec) -> list[dict[str, Any]]:
    """The settings of a new REST API draft that Try it has not proved for the draft as it is now. The person ticks
    each one before Approve (D153's list)."""
    kept = draft.get("rest_checks")
    if not kept or spec.source.connector != CONNECTOR:
        return []
    source = spec.source.model_dump(mode="json")
    paths = [spec.column(k).source for k in spec.key]
    notes = {k["id"]: k for k in kept.get("settings") or []}
    try:
        connection = saved_connection_or_none(settings, rest_system(settings, spec.domain, spec.source.system))
    except (RestSourceError, LookupError):
        connection = None
    columns = {c.name: c.source for c in spec.columns}
    out = []
    for item in MUST_CHECK:
        before = kept.get("fingerprints", {}).get(item)
        if before and before == _fingerprint(item, source, paths, columns, connection):
            continue
        if before:
            note = "This setting or the connection changed after Try it. "
        else:
            note = f"{notes[item]['note']} " if item in notes else ""
        if item == "date_filter" and source["extract"] == "full":
            text = "Every run reads everything. Check that this is what you want."
        else:
            text = f"{note}PRISM has not checked it against the API. Check it with the API's team."
        out.append({"id": f"rest_{item}", "label": LABELS[item], "text": text, "changed": bool(before)})
    return out


LIST_SHOWN = "[a list, kept as JSON text]"


def _label_lists(guard: Any, rows: list[dict[str, str]]) -> set[str]:
    """The columns that hold a list as JSON text. Each takes the strictest label found inside it, and the AI never
    sees its text: a list can carry names and phone numbers no column name shows (D154)."""
    found: dict[str, list[dict[str, str]]] = {}
    for row in rows[:500]:
        for name, text in row.items():
            if text[:1] not in "[{" or not text:
                continue
            try:
                value = json_path.loads(text)
            except ValueError:
                continue
            items = found.setdefault(name, [])
            for item in value if isinstance(value, list) else [value]:
                items.append({json_path.format_path(p): json_path.to_text(v) for p, v in json_path.leaf_paths(item)})
    for name, items in found.items():
        label = guard.scheme.label_from_name(name)
        for inner in {k for i in items for k in i}:
            label = guard.scheme.stricter(label, guard.scheme.label_from_name(inner))
            label = guard.scheme.stricter(label, guard.scheme.label_from_values(i.get(inner) for i in items))
        if label:
            guard.known[name.lower()] = label
    return set(found)


def _free_names(tables: list[dict[str, Any]], taken: set[str]) -> list[dict[str, Any]]:
    """Each item row also has the key of its record, so a column of the item with that name gets another one."""
    for t in tables:
        for c in t["columns"]:
            if c["name"] in taken:
                old, new = c["name"], f"{t['name']}_{c['name']}"
                while new in taken | {x["name"] for x in t["columns"]}:
                    new += "_2"
                c["name"] = new
                t["key"] = [new if k == old else k for k in t["key"]]
    return tables


# The draft -----------------------------------------------------------------------------------------------------

def draft_object(settings: Settings, domain: str, system: str, obj: str, source: dict[str, Any], sample_id: str, *,
                 key: list[str] | None = None, use_ai: bool = False,
                 lists: dict[str, str] | None = None) -> dict[str, Any]:
    """A draft for a new object from the settings and a profiled sample: by rules, or AI with the rules as fallback.
    The AI names and describes columns; it never changes the source settings, which only evidence fills in, nor the
    tables for lists. `lists` gives the choice for each list: a table, its text in one column, or nothing."""
    from prism.core import ai_draft, json_source, sensitive_data

    dom = catalog.load_domain(settings, domain)
    rest_system(settings, domain, system)
    if not catalog._safe_name(obj):
        raise RestSourceError("the object name must be snake_case (lowercase letters, digits, underscores)")
    if obj in catalog._object_paths(settings, domain):
        raise RestSourceError(f"{domain}.{obj} already exists. Edit its spec instead")
    existing = lifecycle.open_draft(settings, domain, obj)
    if existing:
        return existing
    profile = catalog.profile_sample(settings, sample_id)
    data = onboard.draft_from_profile(profile, domain=domain, system=system, obj=obj, owner=dom.owner, zones=False)
    names = {c["name"] for c in data["columns"]}
    if key:
        unknown = [k for k in key if k not in names]
        if unknown:
            raise RestSourceError(f"key columns not in the column list: {', '.join(unknown)}")
        data["key"] = key
        for c in data["columns"]:
            c["required"] = c["name"] in key
    found = _sample_lists(settings, sample_id, data["key"], lists, source.get("time_zone") or "UTC")
    gone = {one["path"] for one in found["lists"] if one["choice"] != json_onboard.TEXT}
    if clash := sorted(c["name"] for c in data["columns"] if c["source"] in gone and c["name"] in data["key"]):
        raise RestSourceError(f"{', '.join(clash)} holds a list, so it cannot be in the key. Pick another column")
    data["columns"] = [c for c in data["columns"] if c["source"] not in gone]
    profile["columns"] = [c for c in profile["columns"] if c["header"] not in gone]
    src = {k: v for k, v in _clean_source(source).items() if k in RestApiSource.model_fields}
    src.update(system=system, connector=CONNECTOR)
    if src.get("extract") != "incremental":
        src.pop("window", None)
        src.pop("recheck", None)
    data.update(description=f"Read from the REST API at {src.get('request', {}).get('path')}.", source=src,
                load_mode="incremental_file", schema_change="allow_new_columns",
                child_tables=json_onboard.child_table_specs(found))
    try:
        checked = ObjectSpec.model_validate(data)
    except ValidationError as exc:
        raise RestSourceError(friendly_errors(exc)) from exc
    data["source"] = checked.source.model_dump(mode="json")

    extra: dict[str, Any] = {"sample_id": sample_id, "drafter": "rules", "ai": None,
                             "rest_checks": _read_checks(settings, sample_id)}
    rows = [{k: v for k, v in row.items() if k not in gone} for row in
            ai_draft.read_sample_rows(onboard.get_sample(settings, sample_id)["path"], onboard.PROFILE_ROWS)]
    guard = sensitive_data.Guard.for_settings(settings)
    as_text = _label_lists(guard, rows)
    data = ai_draft.label_columns(data, guard, rows)
    tables = data.pop("child_tables")
    for table, profiled in zip(tables, [t for t in found["child_tables"] if t["columns"]]):
        json_onboard.label_columns(table["columns"], profiled["columns"], guard)
    if use_ai:
        from prism.core import llm

        for c in profile["columns"]:
            if c["header"] in as_text:
                c["examples"] = [LIST_SHOWN]
        shown = [{k: LIST_SHOWN if k in as_text and v else v for k, v in r.items()}
                 for r in rows[:ai_draft.SAMPLE_ROWS]]
        result = ai_draft.draft_with_ai(llm.load_llm_settings(settings), profile, shown, data, check_rows=rows,
                                        guard=guard)
        data = result.pop("spec")
        extra.update(drafter=result["drafter"], ai=result)
    data["child_tables"] = _free_names(tables, set(data["key"]))
    json_source.learn(settings, checked, [c["source"] for c in data["columns"]] + found["attributes"])
    return lifecycle.create_draft(settings, domain, obj, data, None, source="onboard", extra=extra)
