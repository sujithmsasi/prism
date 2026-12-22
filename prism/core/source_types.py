"""Source types for onboarding: which kinds of source PRISM knows, and drafts for the ones that do not run yet (D53).

The onboarding wizard starts by asking for the source type. File based and JDBC sources go to the flows that
already run (sample upload and profiling; table import). CDC (Qlik or AWS DMS), Kafka and Salesforce (Bulk API,
AppFlow or Pub/Sub API) get a connection-details form: the details are saved in the spec's source block under
their own connector, the object is drafted, reviewed and published like any other, and Run says "not available
yet" until an engine for that connector exists.
"""

from __future__ import annotations

import re
from typing import Any

from prism.core import catalog, lifecycle, local_systems, onboard
from prism.core.config import Settings
from prism.core.onboard import GENERATED_TESTS
from prism.core.spec import ObjectSpec, SourceSystem, default_method, method_only_name

SOURCE_TYPES: list[dict[str, Any]] = [
    {"id": "file", "label": "File based", "connector": "file_csv", "runs": True,
     "hint": "CSV files delivered to a landing folder."},
    {"id": "json", "label": "JSON files", "connector": "file_json", "runs": True,
     "hint": "JSON files of any size, with lists inside the records. PRISM splits a very large file part by part."},
    {"id": "jdbc", "label": "JDBC", "connector": "jdbc", "runs": True,
     "hint": "Tables read from a database; import several tables at once."},
    {"id": "cdc_qlik", "label": "CDC (Qlik)", "connector": "cdc", "cdc_tool": "qlik", "runs": True,
     "hint": "Change files written by Qlik Replicate: one row per insert, update or delete."},
    {"id": "cdc_aws_dms", "label": "CDC (AWS DMS)", "connector": "cdc", "cdc_tool": "aws_dms", "runs": True,
     "hint": "Full-load and change files written by AWS Database Migration Service (CSV or Parquet), with the "
             "Op column."},
    {"id": "kafka", "label": "Kafka", "connector": "kafka", "runs": False,
     "hint": "Messages read from a Kafka topic."},
    {"id": "salesforce", "label": "Salesforce", "connector": "salesforce", "runs": False,
     "hint": "A Salesforce object, read through one of three APIs.",
     "options": [
         {"id": "bulk_api", "label": "Bulk API", "runs": True,
          "hint": "Bulk API 2.0 query jobs: the object's records as CSV, full or incremental. Best for large objects."},
         {"id": "rest_api", "label": "REST API", "runs": True,
          "hint": "REST query pages of up to 2,000 records: no job to wait for. Best for small objects."},
         {"id": "appflow", "label": "AppFlow", "runs": True,
          "hint": "PRISM generates an Amazon AppFlow flow that copies the object to landing, then loads it."},
         {"id": "pubsub_api", "label": "Pub/Sub API", "runs": True,
          "hint": "Change events from the object's channel; locally, Run now listens for a few minutes."},
     ]},
    {"id": "rest_api", "label": "REST API", "connector": "rest_api", "runs": True,
     "hint": "Records read from any web API that returns JSON. Start from a curl command or a sample answer."},
]

# Columns a change file always carries, by CDC tool: (column name, source header, description).
CDC_COLUMNS = {
    "qlik": (("header__change_oper", "header__change_oper", "Operation: I insert, U update, D delete"),
             ("header__change_seq", "header__change_seq", "Orders changes to the same key")),
    "aws_dms": (("op", "Op", "Operation: I insert, U update, D delete"),
                ("transact_seq", "transact_seq", "Orders changes to the same key")),
}
SALESFORCE_WATERMARK = ("system_modstamp", "SystemModstamp")


class SourceTypeError(ValueError):
    pass


def source_types() -> list[dict[str, Any]]:
    return SOURCE_TYPES


def _snake(value: str, what: str) -> str:
    value = (value or "").strip()
    if not re.fullmatch(r"[a-z][a-z0-9_]*", value):
        raise SourceTypeError(f"{what} must be snake_case (lowercase letters, digits, underscores)")
    return value


def add_system(settings: Settings, domain: str, name: str, connector: str, cdc_tool: str | None = None,
               description: str | None = None) -> dict[str, Any]:
    """Add a file, cdc, kafka, salesforce or rest_api source system from the UI (jdbc systems go through jdbc_source)."""
    dom = catalog.load_domain(settings, domain)
    name = _snake(name, "system name")
    if name in {s.name for s in dom.source_systems}:
        raise SourceTypeError(f"{domain} already has a source system named {name}")
    if method_only_name(name):
        raise SourceTypeError(method_only_name(name))
    if connector == "jdbc":
        raise SourceTypeError("add jdbc systems with their connection (Add database source)")
    try:
        system = SourceSystem(name=name, methods=[default_method(domain, name, connector, cdc_tool)],
                              description=(description or "").strip() or f"{connector} source added from the UI.")
    except ValueError as exc:
        raise SourceTypeError(str(exc)) from exc
    local_systems.add(settings, domain, system)
    return system.model_dump(mode="json", exclude_none=True)


def _columns_from_names(names: list[str]) -> list[dict[str, Any]]:
    out, used = [], set()
    for header in names:
        header = header.strip()
        if not header:
            continue
        name = onboard.snake_case(header) or "column"
        while name in used:
            name += "_2"
        used.add(name)
        out.append({"name": name, "source": header, "type": "string", "required": False, "pattern": None,
                    "time_zone_from": None, "description": None})
    return out


QLIK_HEADER_DESC = {
    "header__change_seq": "Qlik change sequence: commit time and a change number, increases monotonically",
    "header__change_oper": "I, U, D or B (before-image)",
    "header__timestamp": "Original change time in UTC",
    "header__change_mask": "Bit mask of the changed columns (hex)",
    "header__stream_position": "Position in the source log",
    "header__operation": "INSERT, UPDATE, DELETE or BEFOREIMAGE",
    "header__transaction_id": "Source transaction id",
}
_ID_LIKE = re.compile(r"(id|reference|ref|number|key|code)$", re.I)


def _qlik_sample_columns(cols: list[dict[str, Any]], key_cols: list[str], profile: dict[str, Any],
                         src: dict[str, Any]) -> list[str]:
    """Columns of a profiled Qlik change file keep their header__ names, as Qlik writes them, so op_column,
    sequence_column and header_prefix name real columns and the header columns stay out of the record hash.
    Profiling would turn header__change_oper into header_change_oper and type header__change_seq (a 35-digit
    number) as bigint; header columns are read as text, except header__timestamp. The profile's candidate key is
    unique per change row (sequence and operation), not per business row, so the key is taken from the table's
    own columns instead (D108). Returns the key."""
    prefix = (src.get("header_prefix") or "").lower()
    if not prefix:
        return key_cols
    renamed: dict[str, str] = {}
    for c in cols:
        header = c["source"].strip().lower()
        if not header.startswith(prefix) or not re.fullmatch(r"[a-z][a-z0-9_]*", header):
            continue
        renamed[c["name"]] = header
        c["name"] = header
        c["type"] = "timestamp" if c["type"] == "timestamp" else "string"
        c["pattern"] = None
        c["required"] = header in (src.get("op_column"), src.get("sequence_column"))
        c["description"] = c.get("description") or QLIK_HEADER_DESC.get(header)
    header_names = set(renamed.values())
    if "header__timestamp" in header_names and next(c for c in cols if c["name"] == "header__timestamp")["type"] \
            == "timestamp":
        src.setdefault("timestamp_column", "header__timestamp")
    key = [renamed.get(k, k) for k in key_cols]
    if key and not header_names.intersection(key):
        return key
    filled = {p["header"] for p in profile.get("columns", []) if p.get("nulls") == 0}
    business = [c for c in cols if c["name"] not in header_names]
    pick = (next((c for c in business if c["source"] in filled and _ID_LIKE.search(c["name"])), None)
            or next((c for c in business if c["source"] in filled), None) or next(iter(business), None))
    if pick is None:
        return key
    pick["required"] = True
    return [pick["name"]]


def _ensure(columns: list[dict[str, Any]], name: str, header: str, type_: str, description: str) -> None:
    if not any(c["name"] == name or c["source"] == header for c in columns):
        columns.append({"name": name, "source": header, "type": type_, "required": True, "pattern": None,
                        "time_zone_from": None, "description": description})


DMS_TIMESTAMP_DESC = "DMS TimestampColumnName: commit time in the source (UTC); for full-load rows, when DMS read the row"


def _dms_layout(src: dict[str, Any], cols: list[dict[str, Any]], *, sample: bool) -> None:
    """AWS DMS defaults (D98): CSV without a header row, LOAD* full-load files without the Op column. A file
    without a header is read by column order, so the columns are put in the order DMS writes them: Op, the
    endpoint's timestamp column when it has one, the table's columns, then transact_seq ($AR_H_CHANGE_SEQ from a
    transformation rule, empty during the full load, so not required)."""
    (op, op_src, op_desc), (seq, seq_src, seq_desc) = CDC_COLUMNS["aws_dms"]
    fmt = src.setdefault("file_format", "csv")
    if fmt not in ("csv", "parquet"):
        raise SourceTypeError("file format must be csv or parquet")
    if src.get("file_pattern") in (None, "*.csv") and fmt == "parquet":
        src["file_pattern"] = "*.parquet"
    if fmt == "csv":
        header = src.get("csv_header")
        src["csv_header"] = header in (True, "true", "yes") or (header is None and sample)
    else:
        src.pop("csv_header", None)
    src.setdefault("full_load_pattern", "LOAD*")
    ts = src.get("timestamp_column")
    if ts:
        src["timestamp_column"] = ts = onboard.snake_case(ts) or ts
    lead = []
    for name, header, type_, desc, required in ((src["op_column"], op_src if src["op_column"] == op else src["op_column"],
                                                 "string", op_desc, True),
                                                (ts, ts, "timestamp", DMS_TIMESTAMP_DESC, True)):
        if not name:
            continue
        found = next((c for c in cols if c["name"] == name or c["source"] == header), None)
        if found is None:
            found = {"name": name, "source": header, "type": type_, "required": required, "pattern": None,
                     "time_zone_from": None, "description": desc}
        else:
            cols.remove(found)
        lead.append(found)
    cols[:0] = lead
    if src["sequence_column"] == seq and not any(c["name"] == seq or c["source"] == seq_src for c in cols):
        cols.append({"name": seq, "source": seq_src, "type": "string", "required": False, "pattern": None,
                     "time_zone_from": None,
                     "description": "$AR_H_CHANGE_SEQ from a DMS transformation rule; orders changes, empty in the full load"})


def draft_object(settings: Settings, domain: str, system: str, obj: str, source: dict[str, Any], *,
                 columns: list[str] | None = None, key: list[str] | None = None,
                 sample_id: str | None = None) -> dict[str, Any]:
    """Draft a new object for a cdc, kafka or salesforce method of a system from its connection details.

    The method is source["connector"] (D104); left out, the system's only cdc, kafka or salesforce method. The
    system must have the method: the UI adds it first (system_methods.add_method).

    Columns come from a sample file (profiled like any upload) or from a list of names (typed as string, to be
    refined in the spec editor). Columns the connector needs (CDC operation and sequence, the Salesforce
    watermark) are added when missing.
    """
    dom = catalog.load_domain(settings, domain)
    systems = {s.name: s for s in dom.source_systems}
    if system not in systems:
        raise SourceTypeError(f"{system!r} is not a source system of {domain}")
    sys = systems[system]
    connector = source.get("connector") or None
    if connector is None:
        options = [c for c in sys.connectors if c not in ("file_csv", "file_json", "jdbc", "rest_api")]
        if not options:
            raise SourceTypeError(f"{system!r} has no CDC, Kafka or Salesforce method. Add one to the system first. "
                                  "File and jdbc objects come from a sample file or from importing tables")
        if len(options) != 1:
            raise SourceTypeError(f"say which method of {system!r} the object uses (source.connector)")
        connector = options[0]
    if connector == "rest_api":
        raise SourceTypeError("REST API objects are onboarded from a curl command, a sample answer or the form")
    if connector in ("file_csv", "file_json", "jdbc"):
        raise SourceTypeError(f"{connector} objects are onboarded from a sample file or by importing tables")
    method = sys.method(connector)
    if method is None:
        raise SourceTypeError(f"{system!r} has no {connector} method; add it to the system first")
    obj = _snake(obj, "object name")
    if obj in catalog._object_paths(settings, domain):
        raise SourceTypeError(f"{domain}.{obj} already exists; edit its spec instead")
    existing = lifecycle.open_draft(settings, domain, obj)
    if existing:
        return existing

    key_cols: list[str]
    if sample_id:
        profile = catalog.profile_sample(settings, sample_id)
        base = onboard.draft_from_profile(profile, domain=domain, system=system, obj=obj, owner=dom.owner)
        cols, key_cols = base["columns"], base["key"]
        origin = f"the sample {profile['sample']['name']}"
    else:
        cols = _columns_from_names(columns or [])
        if not cols:
            raise SourceTypeError("give the object's columns, or a sample file to profile")
        names = [c["name"] for c in cols]
        key_cols = [onboard.snake_case(k) for k in (key or []) if k.strip()] or names[:1]
        unknown = [k for k in key_cols if k not in names]
        if unknown:
            raise SourceTypeError(f"key columns not in the column list: {unknown}")
        origin = "connection details"
    for c in cols:
        if c["name"] in key_cols:
            c["required"] = True

    src: dict[str, Any] = {k: (v.strip() if isinstance(v, str) else v) for k, v in source.items()
                           if v not in (None, "")}
    src.update(system=system, connector=connector)
    if connector == "cdc":
        tool = method.cdc_tool or "qlik"
        (op, op_src, op_desc), (seq, seq_src, seq_desc) = CDC_COLUMNS[tool]
        src.setdefault("location", f"{(method.landing_location or f'landing/{domain}/{system}/').rstrip('/')}/{obj}/")
        src.setdefault("file_pattern", "*.csv")
        src.setdefault("op_column", op)
        src.setdefault("sequence_column", seq)
        if tool == "qlik":  # Qlik writes before-images (B) and header__ columns (D61)
            src.setdefault("op_values", {"insert": "I", "update": "U", "delete": "D", "before_image": "B"})
            src.setdefault("header_prefix", "header__")
            if sample_id:
                key_cols = _qlik_sample_columns(cols, key_cols, profile, src)
            if src["op_column"] == op:
                _ensure(cols, op, op_src, "string", op_desc)
            if src["sequence_column"] == seq:
                _ensure(cols, seq, seq_src, "string", seq_desc)
        else:
            _dms_layout(src, cols, sample=bool(sample_id))
    elif connector == "salesforce":
        api = src.setdefault("api", "bulk_api")
        sobject = src.get("sobject") or ""
        if api == "pubsub_api" and sobject:
            src.setdefault("channel", f"/data/{sobject}ChangeEvent")
        if api == "appflow":  # PRISM generates the flow, daily, unless the form says otherwise (D112)
            af = {k: v for k, v in dict(src.get("appflow") or {}).items() if v not in (None, "")}
            if af.get("flow", "generated") == "generated" and af.get("trigger", "scheduled") == "scheduled":
                af.setdefault("schedule", "rate(1days)")
            src["appflow"] = af
        if src.get("extract") == "incremental" and not src.get("watermark_column"):
            src["watermark_column"] = SALESFORCE_WATERMARK[0]
            _ensure(cols, *SALESFORCE_WATERMARK, "timestamp", "Last modified time, orders incremental extracts")
    load_full = connector == "salesforce" and src.get("extract", "full") == "full"
    data = {
        "spec_version": 1,
        "domain": domain,
        "object": obj,
        "description": f"Onboarded as a {connector} source from {origin}.",
        "owner": dom.owner,
        "source": src,
        "freshness_tier": "near_real_time" if connector in ("kafka", "cdc") or
                          src.get("api") == "pubsub_api" else "end_of_day",
        "load_mode": "full_file" if load_full else "incremental_file",
        "columns": cols,
        "key": key_cols,
        "key_description": "Chosen at onboarding; check it in the spec editor.",
        "base": {"enabled": False, "history": "scd1", "dedupe": "exact_duplicates", "description": None},
        "schema_change": "stop_and_flag",
        "tests": {"generated": list(GENERATED_TESTS), "business": []},
    }
    try:
        ObjectSpec.model_validate(data)
    except ValueError as exc:  # show what the form must fix before a draft exists
        errors = getattr(exc, "errors", list)()
        parts = []
        for e in errors:
            loc = ".".join(str(x) for x in e.get("loc", ()) if x not in ("kafka", "salesforce", "cdc"))
            msg = e["msg"].removeprefix("Value error, ")
            parts.append(f"{loc}: {msg}" if loc else msg)
        raise SourceTypeError("; ".join(parts) or str(exc)) from exc
    return lifecycle.create_draft(settings, domain, obj, data, None, source="onboard",
                                  extra={"sample_id": sample_id, "drafter": "rules", "ai": None})
