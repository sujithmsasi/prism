"""Database sources: connect, list tables, import tables as drafted specs, and run extracts (D49).

The flow the UI drives:

    add or pick a jdbc source system -> save its connection URL (to .env) or use the sample database
    -> test the connection -> list tables (already imported ones are marked) -> import the selected
    tables as drafts (optionally approve, publish and run them in one go) -> Run now extracts the table
    to landing and loads it through staging, datalake and base like any file.

Incremental extracts read rows past the last loaded watermark; the watermark only moves after a load
succeeds, so a failed or stopped load is read again next time.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from prism.connectors.jdbc import DRIVERS, DbConnectionError, Details, build_url, connect, db_types, extract_table, \
    parse_url, safe_label, spec_type, split_url, to_text
from prism.core import catalog, lifecycle, local_systems, onboard, waiting
from prism.core.config import Settings
from prism.core.ledger import Ledger
from prism.core.run_control import RunControl
from prism.core.run_log import log
from prism.core.spec import ENV_VAR, ObjectSpec, SourceSystem, SystemMethod, method_only_name

SAMPLE_DIR = Path("data") / "synthetic" / "out" / "sample_db"
PROFILE_ROWS = 1000
DEFAULT_CHUNK_ROWS = 100_000
WATERMARK_NAMES = re.compile(r"(updated|modified|changed|last_update|last_modified)", re.I)
GENERATED_TESTS = ["key_unique", "key_not_null", "required_not_null", "types_parse", "row_counts"]


class SourceError(ValueError):
    """A connection that is missing or does not work, or a table that cannot be imported."""


# Systems and connections ----------------------------------------------------------------------------

def jdbc_system(settings: Settings, domain: str, system: str) -> SourceSystem:
    spec = catalog.load_domain(settings, domain)
    match = next((s for s in spec.source_systems if s.name == system), None)
    if match is None:
        raise catalog.NotFound(f"source system {domain}.{system} not found")
    if not match.method("jdbc"):
        raise SourceError(f"{system} has no JDBC method; add JDBC to the system to list its tables")
    return match


def _ref(system: SourceSystem) -> str | None:
    """The env var or secret holding the system's database connection: its JDBC method's connection_ref (D104)."""
    return system.connection_ref_for("jdbc")


def sample_url() -> str:
    from data.synthetic.sample_db import SAMPLE_URL

    return SAMPLE_URL


def ensure_sample(settings: Settings) -> Path:
    from data.synthetic.sample_db import ensure_sample_db

    return ensure_sample_db(settings.root / SAMPLE_DIR)


def connection_url(settings: Settings, system: SourceSystem) -> str | None:
    return local_systems.env_value(settings, _ref(system) or "")[0] if _ref(system) else None


def _require_url(settings: Settings, system: SourceSystem) -> str:
    url = connection_url(settings, system)
    if not url:
        raise SourceError(f"the connection for {system.name} is not set. Add it on the source system's Connection "
                          f"tab, or set {_ref(system)} in .env")
    if url == sample_url():
        ensure_sample(settings)
    return url


def _details_view(url: str | None) -> dict[str, Any] | None:
    """The form fields of the saved connection, without the password, to refill the form."""
    if not url:
        return None
    try:
        return parse_url(url).public()
    except DbConnectionError:
        return None  # an odbc: or custom URL entered as text


def connection_view(settings: Settings, domain: str, system: str) -> dict[str, Any]:
    sys = jdbc_system(settings, domain, system)
    url, source = local_systems.env_value(settings, _ref(sys) or "")
    return {
        "system": sys.name,
        "connection_ref": _ref(sys),
        "configured": bool(url),
        "source": source,
        "label": safe_label(url) if url else None,
        "is_sample": url == sample_url(),
        "sample_url": sample_url(),
        "details": None if url == sample_url() else _details_view(url),
        "drivers": [{"name": k, "label": d.label} for k, d in sorted(DRIVERS.items())],
        "local": sys.name in {s.name for s in local_systems.load(settings, domain)},
    }


def database_types() -> list[dict[str, Any]]:
    """Database types the Add database source form offers, with the library each needs and whether it is installed."""
    return db_types()


def _check_url(url: str) -> None:
    try:
        split_url(url)
    except DbConnectionError as exc:
        raise SourceError(str(exc)) from exc


def resolve_url(settings: Settings, sys: SourceSystem | None, url: str | None = None,
                details: dict[str, Any] | None = None) -> str:
    """The connection URL from a typed URL or from the form fields (database type, host, sign-in, ...).

    A blank password keeps the saved one when the type, host and user are unchanged, so editing the port
    does not mean typing the password again.
    """
    if details:
        try:
            d = Details(db_type=str(details.get("db_type", "")), host=str(details.get("host") or ""),
                        port=int(details["port"]) if details.get("port") not in (None, "") else None,
                        database=str(details.get("database") or ""), auth=str(details.get("auth") or ""),
                        username=str(details.get("username") or ""), password=str(details.get("password") or ""),
                        options={str(k): str(v) for k, v in (details.get("options") or {}).items()})
        except (TypeError, ValueError) as exc:
            raise SourceError("port must be a number") from exc
        saved = connection_url(settings, sys) if sys else None
        if not d.password and saved:
            try:
                old = parse_url(saved)
            except DbConnectionError:
                old = None
            if old and (old.db_type, old.host.lower(), old.username) == (d.db_type, d.host.lower(), d.username):
                d.password = old.password
        try:
            return build_url(d)
        except DbConnectionError as exc:
            raise SourceError(str(exc)) from exc
    url = (url or "").strip()
    if url:
        _check_url(url)
    return url


def save_connection(settings: Settings, domain: str, system: str, url: str | None,
                    details: dict[str, Any] | None = None) -> dict[str, Any]:
    """Write the URL (typed, or built from the form fields) to .env under the system's connection_ref.
    Nothing given clears it."""
    sys = jdbc_system(settings, domain, system)
    target = resolve_url(settings, sys, url, details)
    local_systems.write_env(settings, _ref(sys) or "", target or None)
    return connection_view(settings, domain, system)


def use_sample(settings: Settings, domain: str, system: str) -> dict[str, Any]:
    ensure_sample(settings)
    return save_connection(settings, domain, system, sample_url())


def _test(settings: Settings, target: str) -> dict[str, Any]:
    try:
        if target == sample_url():
            ensure_sample(settings)
        with connect(target, settings.root) as conn:
            tables = conn.tables()
    except (SourceError, DbConnectionError) as exc:
        return {"ok": False, "message": str(exc), "label": safe_label(target), "tables": 0}
    schemas = sorted({t.schema for t in tables})
    return {"ok": True, "message": f"Connected: {len(tables)} tables in {len(schemas)} schemas",
            "label": safe_label(target), "tables": len(tables), "schemas": schemas}


def test_connection(settings: Settings, domain: str, system: str, url: str | None = None,
                    details: dict[str, Any] | None = None) -> dict[str, Any]:
    """Open the connection (the saved one, or unsaved form values) and count the tables."""
    sys = jdbc_system(settings, domain, system)
    try:
        target = resolve_url(settings, sys, url, details) or _require_url(settings, sys)
    except SourceError as exc:
        return {"ok": False, "message": str(exc), "label": None, "tables": 0}
    return _test(settings, target)


def test_new_connection(settings: Settings, url: str | None = None,
                        details: dict[str, Any] | None = None) -> dict[str, Any]:
    """Test form values before the source system exists (Add database source)."""
    try:
        target = resolve_url(settings, None, url, details)
    except SourceError as exc:
        return {"ok": False, "message": str(exc), "label": None, "tables": 0}
    if not target:
        return {"ok": False, "message": "enter the connection details first", "label": None, "tables": 0}
    return _test(settings, target)


def add_system(settings: Settings, domain: str, name: str, description: str | None = None,
               url: str | None = None, use_sample_db: bool = False,
               details: dict[str, Any] | None = None) -> dict[str, Any]:
    """Add a jdbc source system to a domain from the UI. The URL goes to .env, never into the spec."""
    dom = catalog.load_domain(settings, domain)
    name = (name or "").strip()
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise SourceError("system name must be snake_case (lowercase letters, digits, underscores)")
    if name in {s.name for s in dom.source_systems}:
        raise SourceError(f"{domain} already has a source system named {name}")
    if method_only_name(name):
        raise SourceError(method_only_name(name))
    ref = f"PRISM_{name.upper()}_URL"
    if not ENV_VAR.match(ref):
        raise SourceError("system name gives an invalid env var name")
    target = "" if use_sample_db else resolve_url(settings, None, url, details)
    db_label = ""
    if details and details.get("db_type") in {t["name"]: t for t in db_types()}:
        db_label = next(t["label"] for t in db_types() if t["name"] == details["db_type"])
    system = SourceSystem(name=name, methods=[SystemMethod(connector="jdbc", connection_ref=ref)],
                          description=(description or "").strip()
                          or (f"{db_label} database added from the UI." if db_label else "Database source added from the UI."))
    local_systems.add(settings, domain, system)
    if use_sample_db:
        use_sample(settings, domain, name)
    elif target:
        local_systems.write_env(settings, ref, target)
    return connection_view(settings, domain, name)


# Listing and importing tables ------------------------------------------------------------------------

def _imported(settings: Settings, domain: str, system: str) -> tuple[dict[tuple[str, str], str], dict[tuple[str, str], dict]]:
    """(schema, table) -> object name for published objects, and -> open draft for new objects."""
    objects: dict[tuple[str, str], str] = {}
    for name, path in catalog._object_paths(settings, domain).items():
        from prism.core.spec_io import load_object_spec

        spec = load_object_spec(path)
        src = spec.source
        if src.connector == "jdbc" and src.system == system:
            objects[(src.source_schema.lower(), src.source_table.lower())] = name
    drafts: dict[tuple[str, str], dict] = {}
    for d in lifecycle.list_drafts(settings, domain, open_only=True):
        src = (d.get("spec") or {}).get("source") or {}
        if src.get("connector") == "jdbc" and src.get("system") == system and d["object"] not in objects.values():
            drafts[(str(src.get("source_schema", "")).lower(), str(src.get("source_table", "")).lower())] = d
    return objects, drafts


def list_tables(settings: Settings, domain: str, system: str) -> dict[str, Any]:
    sys = jdbc_system(settings, domain, system)
    url = _require_url(settings, sys)
    objects, drafts = _imported(settings, domain, system)
    out = []
    try:
        with connect(url, settings.root) as conn:
            for t in conn.tables():
                cols = conn.describe(t.schema, t.table)
                k = (t.schema.lower(), t.table.lower())
                draft = drafts.get(k)
                out.append({
                    "schema": t.schema, "table": t.table, "kind": t.kind, "columns": len(cols),
                    "primary_key": [c.name for c in sorted((c for c in cols if c.pk_position), key=lambda c: c.pk_position)],
                    "rows": conn.row_count(t.schema, t.table),
                    "object": objects.get(k), "draft_id": draft["id"] if draft else None,
                    "draft_object": draft["object"] if draft else None,
                })
    except DbConnectionError as exc:
        raise SourceError(str(exc)) from exc
    return {"system": system, "label": safe_label(url), "tables": out}


def _object_name(table: str, schema: str, system: str, taken: set[str]) -> str:
    for candidate in (onboard.snake_case(table), onboard.snake_case(f"{schema}_{table}"),
                      onboard.snake_case(f"{system}_{schema}_{table}")):
        if candidate not in taken:
            return candidate
    n = 2
    while f"{onboard.snake_case(table)}_{n}" in taken:
        n += 1
    return f"{onboard.snake_case(table)}_{n}"


def draft_from_table(conn, *, domain: str, system: str, schema: str, table: str, obj: str,
                     owner: str, sample_rows: int = PROFILE_ROWS) -> dict[str, Any]:
    """Rule-based spec from the table's metadata: names, types, nullability and primary key.

    Types come from the declared column types; columns declared without a type (possible in SQLite) are
    profiled on a sample with the same parser staging uses. Without a primary key, the key is suggested
    from the sample like file onboarding does.
    """
    cols = conn.describe(schema, table)
    names = [c.name for c in cols]
    rows = [[to_text(v) for v in r] for r in conn.sample(schema, table, names, sample_rows)]
    total = conn.row_count(schema, table)
    used: set[str] = set()
    columns = []
    for i, c in enumerate(cols):
        name = onboard.snake_case(c.name)
        while name in used:
            name += "_2"
        used.add(name)
        type_name = spec_type(c.db_type) or onboard.infer_type([r[i] for r in rows])
        columns.append({"name": name, "source": c.name, "type": type_name, "required": not c.nullable,
                        "pattern": None, "time_zone_from": None, "description": None})
    by_source = {c["source"]: c for c in columns}
    pk = [c.name for c in sorted((c for c in cols if c.pk_position), key=lambda c: c.pk_position)]
    key_note = "Primary key of the source table."
    if not pk:
        stats = {h: {"nulls": sum(1 for r in rows if not r[i]), "distinct": len({r[i] for r in rows if r[i]})}
                 for i, h in enumerate(names)}
        pk = onboard.candidate_key(names, rows, stats) if rows else names[:1]
        key_note = "The table has no primary key: suggested from a sample as the smallest set of filled, unique columns."
    for k in pk:
        by_source[k]["required"] = True
    watermark = next((c["name"] for c in columns if c["source"] not in pk and c["type"] == "timestamp"
                      and WATERMARK_NAMES.search(c["source"])), None)
    if watermark:
        by_source_name = {c["name"]: c for c in columns}
        by_source_name[watermark]["required"] = True
        by_source_name[watermark]["description"] = "Last change time in the source; incremental watermark"
    return {
        "spec_version": 1,
        "domain": domain,
        "object": obj,
        "description": f"Imported from {system}: table {schema}.{table}"
                       + (f" ({total:,} rows at import)." if total is not None else "."),
        "owner": owner,
        "source": {"system": system, "connector": "jdbc", "source_schema": schema, "source_table": table,
                   "extract": "incremental" if watermark else "full", "watermark_column": watermark,
                   "description": None},
        "group": schema or None,
        "tags": [] if watermark else ["full_load"],
        "freshness_tier": "end_of_day",
        "load_mode": "incremental_file" if watermark else "full_file",
        "columns": columns,
        "key": [by_source[k]["name"] for k in pk],
        "key_description": key_note,
        "base": {"enabled": False, "history": "scd1", "dedupe": "exact_duplicates", "description": None},
        "schema_change": "stop_and_flag",
        "tests": {"generated": list(GENERATED_TESTS), "business": []},
    }


def import_tables(settings: Settings, domain: str, system: str, tables: list[dict[str, str]], *,
                  publish: bool = False, run: bool = False) -> dict[str, Any]:
    """Draft a spec per selected table. With publish, approve and publish each draft; with run, also load it.

    Tables already in PRISM are reported and left alone; a table with an open draft returns that draft.
    """
    if not tables:
        raise SourceError("select at least one table to import")
    dom = catalog.load_domain(settings, domain)
    sys = jdbc_system(settings, domain, system)
    url = _require_url(settings, sys)
    objects, drafts = _imported(settings, domain, system)
    taken = set(catalog._object_paths(settings, domain)) | {d["object"] for d in
                                                            lifecycle.list_drafts(settings, domain, open_only=True)}
    results: list[dict[str, Any]] = []
    try:
        with connect(url, settings.root) as conn:
            known = {(t.schema.lower(), t.table.lower()): t for t in conn.tables()}
            for item in tables:
                schema, table = str(item.get("schema", "")), str(item.get("table", ""))
                k = (schema.lower(), table.lower())
                entry: dict[str, Any] = {"schema": schema, "table": table}
                results.append(entry)
                if k not in known:
                    entry.update(status="error", message=f"table {schema}.{table} not found in the database")
                    continue
                if k in objects:
                    entry.update(status="exists", object=objects[k], message="already in PRISM")
                    continue
                if k in drafts:
                    entry.update(status="drafted", object=drafts[k]["object"], draft_id=drafts[k]["id"],
                                 message="an open draft exists")
                    continue
                t = known[k]
                obj = _object_name(t.table, t.schema, system, taken)
                taken.add(obj)
                data = draft_from_table(conn, domain=domain, system=system, schema=t.schema, table=t.table,
                                        obj=obj, owner=dom.owner, sample_rows=profile_rows(settings))
                draft = lifecycle.create_draft(settings, domain, obj, data, None, source="jdbc_import",
                                               extra={"drafter": "rules", "ai": None})
                entry.update(status="drafted", object=obj, draft_id=draft["id"],
                             message="drafted" if draft["valid"] else "drafted with validation errors")
    except DbConnectionError as exc:
        raise SourceError(str(exc)) from exc

    for entry in results:
        if not publish or entry["status"] != "drafted":
            continue
        try:
            catalog.approve_draft(settings, entry["draft_id"])
            catalog.publish_draft(settings, entry["draft_id"])
            entry.update(status="published", message="approved and published")
        except (lifecycle.LifecycleError, catalog.NotFound) as exc:
            entry["message"] = f"drafted; not published: {exc}"
            continue
        if run:
            spec = catalog.load_object(settings, domain, entry["object"])
            try:
                runs = catalog.run_object(settings, spec)
            except (SourceError, DbConnectionError) as exc:
                entry["message"] = f"published; run failed: {exc}"
                continue
            entry["run"] = runs[-1] if runs else None
    return {"results": results}


# Running extracts ------------------------------------------------------------------------------------

def _state_path(settings: Settings) -> Path:
    return settings.warehouse / "_prism" / "jdbc_watermarks.json"


def _read_state(settings: Settings) -> dict[str, Any]:
    path = _state_path(settings)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _encode(value: Any) -> dict[str, Any]:
    if isinstance(value, datetime):
        return {"type": "datetime", "value": value.isoformat()}
    if isinstance(value, date):
        return {"type": "date", "value": value.isoformat()}
    return {"type": "raw", "value": value}


def _decode(item: dict[str, Any] | None) -> Any:
    if not item:
        return None
    if item.get("type") == "datetime":
        return datetime.fromisoformat(item["value"])
    if item.get("type") == "date":
        return date.fromisoformat(item["value"])
    return item.get("value")


def watermark(settings: Settings, spec: ObjectSpec) -> Any:
    return _decode(_read_state(settings).get(spec.table_name))


def _save_watermark(settings: Settings, spec: ObjectSpec, value: Any, batch_id: str) -> None:
    state = _read_state(settings)
    state[spec.table_name] = {**_encode(value), "batch_id": batch_id}
    path = _state_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")


def start_after(settings: Settings, spec: ObjectSpec, engine: str) -> Any:
    """Where the next incremental extract starts: after the rows that wait in staging, else after the last loaded one (D212)."""
    waits = [b["watermark"] for b in waiting.batches(settings, spec, engine) if b["watermark"]]
    return _decode(json.loads(waits[-1])) if waits else watermark(settings, spec)


def keep_watermark(settings: Settings, spec: ObjectSpec, batch: dict[str, Any]) -> None:
    """A batch that waited in staging is loaded, so the next extract starts after it."""
    if batch["watermark"]:
        _save_watermark(settings, spec, _decode(json.loads(batch["watermark"])), batch["batch_id"])


def forget_watermark(settings: Settings, table_name: str) -> None:
    state = _read_state(settings)
    if state.pop(table_name, None) is not None:
        _state_path(settings).write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")


def run_options(settings: Settings, spec: ObjectSpec) -> list[dict[str, str]]:
    src = spec.source
    if src.extract == "incremental":
        wm = watermark(settings, spec)
        hint = f"Rows with {src.watermark_column} after {wm}" if wm is not None else "First run reads the whole table"
        return [{"value": "extract", "label": f"Extract changes from {src.system}", "hint": hint},
                {"value": "extract_full", "label": "Full re-extract", "hint": "Read the whole table, ignoring the watermark"}]
    return [{"value": "extract", "label": f"Extract table from {src.system}",
             "hint": f"Full snapshot of {src.source_schema}.{src.source_table}"}]


def chunk_rows(settings: Settings) -> int:
    """Rows per landing file part of a database extract (D69): PRISM_JDBC_CHUNK_ROWS, else jdbc.chunk_rows in
    config, else 100,000. 0 turns chunking off."""
    raw = os.environ.get("PRISM_JDBC_CHUNK_ROWS") or settings.jdbc.get("chunk_rows")
    try:
        return max(0, int(raw)) if raw not in (None, "") else DEFAULT_CHUNK_ROWS
    except (TypeError, ValueError):
        return DEFAULT_CHUNK_ROWS


def profile_rows(settings: Settings) -> int:
    raw = settings.jdbc.get("profile_rows")
    try:
        return max(1, int(raw)) if raw not in (None, "") else PROFILE_ROWS
    except (TypeError, ValueError):
        return PROFILE_ROWS


def run_extract(settings: Settings, spec: ObjectSpec, engine, *, full: bool = False,
                force: bool = False, business_date: date | None = None, staging_only: bool = False) -> list[dict[str, Any]]:
    """Extract the table to landing and run it through the pipeline. Returns one run result per landing file.

    The extract streams to disk in parts of chunk_rows rows (D69), and the parts load one after another, so a
    table of millions of rows never sits in memory at once. A full snapshot (load_mode full_file) split into parts
    loads each part without closing keys, then closes, once, the current datalake versions of keys that were in
    none of the parts, exactly as one big file would."""
    from prism.core.pipeline import SKIPPED, SUCCEEDED, WAITING, RunResult, run_file

    src = spec.source
    sys = jdbc_system(settings, spec.domain, src.system)
    url = _require_url(settings, sys)
    wm_source = spec.column(src.watermark_column).source if src.watermark_column else None
    incremental = src.extract == "incremental" and wm_source is not None
    # Reprocess (force) reads the whole table again, like Full re-extract; base MERGE skips unchanged rows.
    since = None if (full or force or not incremental) else start_after(settings, spec, engine.name)
    now = datetime.now(timezone.utc)
    target = (settings.landing / spec.domain / src.system / (src.source_schema or "default") / src.source_table
              / f"load_date={now.date().isoformat()}" / f"{src.source_table}_{now.strftime('%Y%m%dT%H%M%S%fZ')}.csv")
    key_sources = [spec.column(k).source for k in spec.key]
    size = chunk_rows(settings)
    log(f"Extract: {src.source_schema}.{src.source_table} from {src.system}"
        + (f", rows after {src.watermark_column} {since}" if since is not None else ", whole table")
        + (f", in parts of {size:,} rows" if size else ""))
    try:
        with connect(url, settings.root) as conn:
            ex = extract_table(conn, src.source_schema, src.source_table, target, key=key_sources,
                               watermark_column=wm_source if incremental else None, since=since,
                               chunk_rows=size or None)
    except DbConnectionError as exc:
        raise SourceError(str(exc)) from exc
    if ex.path is None:
        result = RunResult(batch_id=f"{spec.table_name}_{now.strftime('%Y%m%dT%H%M%S%fZ')}_nochange",
                           file=f"{src.source_schema}.{src.source_table}", status=SKIPPED,
                           message=f"no rows changed since {src.watermark_column} {since}",
                           rows={"file": 0}, started=now.isoformat(), finished=datetime.now(timezone.utc).isoformat(),
                           etl_business_date=(business_date or now.date()).isoformat())
        Ledger(settings.warehouse).record_run({"object": spec.object, "table": spec.table_name, **result.to_dict()})
        return [result.to_dict()]

    total = len(ex.paths)
    log(f"Extract: {ex.rows:,} rows written to landing in {total} file{'s' if total > 1 else ''}")
    snapshot_parts = total > 1 and spec.load_mode == "full_file"
    part_spec = spec.model_copy(update={"load_mode": "incremental_file"}) if snapshot_parts else spec
    keys: set[str] | None = set() if snapshot_parts else None
    info = {"mode": "incremental" if since is not None else "full", "since": str(since) if since else None,
            "rows": ex.rows, "parts": total}
    out: list[dict[str, Any]] = []
    ok = True
    loaded_any = False
    for i, path in enumerate(ex.paths, start=1):
        if total > 1:
            log(f"Extract: loading part {i} of {total} ({path.name})")
        result = run_file(settings, part_spec, path, engine, force=force, now=now, business_date=business_date,
                          part=(i, total), keys_seen=keys, staging_only=staging_only)
        if result.status == SKIPPED:
            if keys is not None:  # unchanged part: its keys are still in the snapshot, never closed
                keys.update(part_keys(settings, part_spec, path, now, business_date))
            path.unlink(missing_ok=True)  # same content as an earlier extract: keep landing tidy
        else:
            loaded_any = True
        d = result.to_dict()
        d["extract"] = {**info, "part": i}
        out.append(d)
        if not result.ok:
            ok = False
            if i < total:
                log(f"Extract: part {i} stopped ({result.status}); parts {i + 1} to {total} are left in landing "
                    "and not loaded", "warn")
            break
    if ok and snapshot_parts and keys is not None and loaded_any:  # every part unchanged: nothing to close
        closed = close_missing_keys(engine, spec, keys, now, business_date, out[-1]["batch_id"])
        out[-1]["rows"]["datalake_deleted"] = out[-1]["rows"].get("datalake_deleted", 0) + closed
        Ledger(settings.warehouse).add_run_rows(out[-1]["batch_id"], datalake_deleted=closed)
        log(f"Datalake: {closed} current version(s) closed for keys missing from the full snapshot")
    if ok and incremental and ex.watermark is not None and out:
        if out[-1]["status"] == SUCCEEDED:
            _save_watermark(settings, spec, ex.watermark, out[-1]["batch_id"])
        elif out[-1]["status"] == WAITING:  # it moves when these rows are loaded
            RunControl(settings.warehouse).set_waiting_watermark(out[-1]["batch_id"], json.dumps(_encode(ex.watermark)))
    return out


def part_keys(settings: Settings, spec: ObjectSpec, path: Path, now: datetime, business_date: date | None) -> set[str]:
    """Key hashes of one landing file part, read and typed like a load (one part fits in memory)."""
    from prism.connectors.file_csv import read_file
    from prism.core.staging import key_hash, type_rows

    read = read_file(settings, spec, path, "keys", now, business_date or now.date())
    return {key_hash(spec, r) for r in type_rows(spec, read.rows).rows}


def close_missing_keys(engine, spec: ObjectSpec, keys: set[str], now: datetime, business_date: date | None,
                       batch_id: str) -> int:
    """Close the current datalake version of every key not in keys (the whole snapshot of a chunked full load).
    `batch_id` is the run that closes them, for the change list (D187)."""
    close = getattr(engine, "close_missing_keys", None)
    if close is None or spec.datalake.history != "scd2":
        return 0
    return close(spec, keys, now, business_date, batch_id)


def sample_changes(settings: Settings, domain: str, system: str) -> dict[str, Any]:
    """Update and add rows in the sample database, so the next incremental run has changes to load."""
    sys = jdbc_system(settings, domain, system)
    if connection_url(settings, sys) != sample_url():
        raise SourceError("changes can only be simulated when the connection is the sample database")
    from data.synthetic.sample_db import apply_changes

    summary = apply_changes(settings.root / SAMPLE_DIR)
    return {"tables": len(summary), "updated": sum(s["updated"] for s in summary.values()),
            "inserted": sum(s["inserted"] for s in summary.values())}
