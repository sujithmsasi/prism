"""Run now for Salesforce objects read through the Bulk API 2.0 or the REST API: pull real records (D120).

PRISM pulls locally what LUMEN pulls in AWS, with the source system's saved connection (a refresh token from Sign in
with Salesforce, or any other saved flow) and the same window rules (D107):

    watermark (the window_end of the last loaded pull, kept in warehouse/_prism/salesforce_watermarks.json)
      -> SOQL: SELECT <the spec's source fields> FROM <sobject>
               WHERE <watermark field> > watermark - 10 minutes AND <watermark field> <= window_end
         (the first pull, a full re-pull and a full extract read the whole object up to window_end)
      -> REST: /query, or /queryAll when deletes is query_all, page by page through nextRecordsUrl
         Bulk API 2.0: a query (or queryAll) job, polled until JobComplete, its CSV read page by page through
         Sforce-Locator
      -> CSV parts in landing, Salesforce field names as the header, Bulk API 2.0's value formats for both APIs
      -> each part through run_file: staging, tests, datalake (SCD2 by SystemModstamp when the spec says so)
      -> the watermark moves to window_end only when every part loaded

Deletes: query_all reads deleted rows with IsDeleted true, which load as deletes (D112's rule in read_file);
key_compare has its own run option that reads every Id and closes current datalake versions whose Id is gone,
refused above 5% (D107, appflow.apply_keys); a full extract closes keys missing from the snapshot, as files do.

Records touched without a change add no version: the record hash leaves out SystemModstamp and LastModifiedDate
(D107), and the 10-minute overlap re-reads a few records each pull for the same reason.
"""

from __future__ import annotations

import csv
import io
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from prism.core.config import Settings
from prism.core.spec import ObjectSpec

PULL_APIS = ("bulk_api", "rest_api")
API_LABEL = {"bulk_api": "Bulk API 2.0", "rest_api": "REST API"}
OVERLAP = timedelta(minutes=10)  # D107: each window starts this long before the last one ended
DEFAULT_PART_ROWS = 50_000       # rows per landing file part, and maxRecords per Bulk results page
DEFAULT_POLL_SECONDS = 2.0
DEFAULT_BULK_TIMEOUT_SECONDS = 900.0
OPTIONS = ("pull", "pull_full", "pull_keys", "demo_changes")
_sleep = time.sleep  # tests replace it so Bulk polling does not wait


def is_pullable(spec: ObjectSpec) -> bool:
    return spec.source.connector == "salesforce" and spec.source.api in PULL_APIS


# Settings ---------------------------------------------------------------------------------------------------

def _number(settings: Settings, key: str, default: float) -> float:
    raw = settings.salesforce.get(key)
    try:
        return float(raw) if raw not in (None, "") else default
    except (TypeError, ValueError):
        return default


def part_rows(settings: Settings) -> int:
    """salesforce.part_rows in config, else 50,000."""
    return max(1, int(_number(settings, "part_rows", DEFAULT_PART_ROWS)))


# Watermarks -------------------------------------------------------------------------------------------------

def _state_path(settings: Settings) -> Path:
    return settings.warehouse / "_prism" / "salesforce_watermarks.json"


def _read_state(settings: Settings) -> dict[str, Any]:
    path = _state_path(settings)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def watermark(settings: Settings, spec: ObjectSpec) -> datetime | None:
    item = _read_state(settings).get(spec.table_name)
    return datetime.fromisoformat(item["window_end"]) if item else None


def _save_watermark(settings: Settings, spec: ObjectSpec, window_end: datetime, batch_id: str, api: str) -> None:
    state = _read_state(settings)
    state[spec.table_name] = {"window_end": window_end.isoformat(), "batch_id": batch_id, "api": api}
    path = _state_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def forget_watermark(settings: Settings, table_name: str) -> None:
    state = _read_state(settings)
    if state.pop(table_name, None) is not None:
        _state_path(settings).write_text(json.dumps(state, indent=2), encoding="utf-8")


# SOQL -------------------------------------------------------------------------------------------------------

def soql_datetime(moment: datetime) -> str:
    """A SOQL dateTime literal: UTC, whole seconds, no quotes."""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def window_end_for(now: datetime) -> datetime:
    """The pull's upper bound: now, rounded up to the next whole second (SOQL literals have no fractions)."""
    now = now.astimezone(timezone.utc)
    return now.replace(microsecond=0) + (timedelta(seconds=1) if now.microsecond else timedelta(0))


def build_soql(spec: ObjectSpec, *, since: datetime | None, window_end: datetime | None,
               fields: list[str] | None = None) -> str:
    from prism.core.appflow import watermark_field

    src = spec.source
    wm = watermark_field(spec)
    where = []
    if wm and since is not None:
        where.append(f"{wm} > {soql_datetime(since - OVERLAP)}")
    if wm and window_end is not None:
        where.append(f"{wm} <= {soql_datetime(window_end)}")
    cols = fields or [c.source for c in spec.columns]
    return f"SELECT {', '.join(cols)} FROM {src.sobject}" + (" WHERE " + " AND ".join(where) if where else "")


# Values -----------------------------------------------------------------------------------------------------

REST_DATETIME = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?)\+0000$")


def rest_value(value: Any) -> str:
    """A REST JSON value written the way Bulk API 2.0 writes it in CSV, so an object's files look the same
    whichever API pulled them: null empty, booleans lower case, datetimes ending in Z."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, Decimal)):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, dict):  # a compound or relationship value: drafts leave these out
        return json.dumps(value, sort_keys=True)
    text = str(value)
    m = REST_DATETIME.match(text)
    return m.group(1) + "Z" if m else text


# Run options ------------------------------------------------------------------------------------------------

def _connection(settings: Settings, spec: ObjectSpec):
    from prism.core import salesforce_source

    system = salesforce_source.salesforce_system(settings, spec.domain, spec.source.system,
                                                spec.source.connection)
    return salesforce_source.saved_credentials(settings, system)


def _is_demo(settings: Settings, spec: ObjectSpec) -> bool:
    try:
        creds = _connection(settings, spec)
    except Exception:  # noqa: BLE001 - no system or no connection: not the demo org
        return False
    return bool(creds and creds.is_demo)


def run_options(settings: Settings, spec: ObjectSpec) -> list[dict[str, str]]:
    from prism.core.appflow import id_column, watermark_field

    src = spec.source
    label = API_LABEL[src.api]
    wm_field = watermark_field(spec)
    if wm_field:
        wm = watermark(settings, spec)
        hint = (f"Records with {wm_field} after {soql_datetime(wm - OVERLAP)} (the last pull, less 10 minutes)"
                if wm else "The first pull reads the whole object")
        out = [{"value": "pull", "label": f"Pull changes with the {label}", "hint": hint},
               {"value": "pull_full", "label": f"Pull the whole object with the {label}",
                "hint": "Ignores the watermark; records that did not change add no version"}]
    else:
        out = [{"value": "pull", "label": f"Pull the whole object with the {label}",
                "hint": "A full snapshot: records missing from it are closed in the datalake"}]
    if src.deletes == "key_compare" and wm_field and id_column(spec):
        out.append({"value": "pull_keys", "label": "Compare Ids for deleted records",
                    "hint": "Reads every Id and closes records deleted for good; refused if it would close more "
                            "than 5%"})
    if _is_demo(settings, spec):
        out.append({"value": "demo_changes", "label": "Change records in the demo org, then pull",
                    "hint": "Three records changed, two added, one deleted and one saved without a change"})
    return out


def options(settings: Settings, spec: ObjectSpec) -> set[str]:
    return {o["value"] for o in run_options(settings, spec)}


# Pulling ----------------------------------------------------------------------------------------------------

class PullError(ValueError):
    """The pull could not run; the message is safe to show."""


def _session(settings: Settings, spec: ObjectSpec):
    from prism.core import salesforce_source

    system = salesforce_source.salesforce_system(settings, spec.domain, spec.source.system,
                                                spec.source.connection)
    creds = salesforce_source._require(settings, system)
    return creds, salesforce_source.session(settings, creds, system)


def _target_dir(settings: Settings, spec: ObjectSpec, now: datetime) -> Path:
    src = spec.source
    return (settings.landing / "salesforce" / spec.domain / src.system / src.sobject
            / f"load_date={now.date().isoformat()}")


def _write_part(path: Path, header: list[str], rows: list[list[str]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    path.write_text(buf.getvalue(), encoding="utf-8")
    return path


def extract(settings: Settings, spec: ObjectSpec, session, soql: str, *, include_deleted: bool, stem: Path,
            fields: list[str]) -> tuple[list[Path], int, dict[str, Any]]:
    """Run the query through the object's API and write it to landing in parts. Returns (parts, rows, info)."""
    from prism.connectors.salesforce import SalesforceError
    from prism.core.run_log import log

    api = spec.source.api
    size = part_rows(settings)
    paths: list[Path] = []
    rows_total = 0
    info: dict[str, Any] = {"api": api, "operation": "queryAll" if include_deleted else "query"}
    try:
        if api == "rest_api":
            buffer: list[list[str]] = []
            pages = 0
            for page in session.query_pages(soql, include_deleted=include_deleted):
                pages += 1
                buffer += [[rest_value(r.get(f)) for f in fields] for r in page]
                while len(buffer) >= size:
                    paths.append(_write_part(stem.with_name(f"{stem.name}_part{len(paths) + 1:05d}.csv"), fields,
                                             buffer[:size]))
                    rows_total += size
                    buffer = buffer[size:]
            if buffer:
                paths.append(_write_part(stem.with_name(f"{stem.name}_part{len(paths) + 1:05d}.csv"), fields, buffer))
                rows_total += len(buffer)
            info["pages"] = pages
        else:
            job = session.bulk_query(
                soql, include_deleted=include_deleted, max_records=size,
                poll_seconds=_number(settings, "bulk_poll_seconds", DEFAULT_POLL_SECONDS),
                timeout_seconds=_number(settings, "bulk_timeout_seconds", DEFAULT_BULK_TIMEOUT_SECONDS),
                sleep=_sleep, on_state=lambda state: log(f"Bulk API: job {state}"))
            info["job_id"] = job.job_id
            log(f"Bulk API: job {job.job_id} complete, {job.records:,} record(s)")
            for raw in job.csv_pages():
                text = raw.decode("utf-8-sig")
                table = list(csv.reader(io.StringIO(text)))
                if len(table) <= 1:
                    continue
                if [h.strip() for h in table[0]] != fields:
                    raise PullError(f"the Bulk API returned columns {table[0]}, expected {fields}")
                paths.append(_write_part(stem.with_name(f"{stem.name}_part{len(paths) + 1:05d}.csv"), fields,
                                         table[1:]))
                rows_total += len(table) - 1
            info["pages"] = job.pages
            if rows_total != job.records:  # a page lost on the way: never load (or move the watermark on) part of it
                raise SalesforceError(f"read {rows_total:,} of {job.records:,} records from Bulk job {job.job_id}; "
                                      "nothing was loaded, run again")
            job.delete()
    except SalesforceError as exc:
        for p in paths:
            p.unlink(missing_ok=True)
        raise PullError(f"{API_LABEL[api]}: {exc}") from exc
    return paths, rows_total, info


def run(settings: Settings, spec: ObjectSpec, engine, *, sample: str | None, force: bool = False,
        business_date: date | None = None) -> list[dict[str, Any]]:
    """Run now for a Bulk API or REST API object: pull (sample None, landed or pull), pull everything
    (pull_full, or Reprocess), compare Ids (pull_keys), or change demo records first (demo_changes)."""
    from prism.connectors.salesforce import SalesforceAuthError
    from prism.core import salesforce_source
    from prism.core.run_log import log

    choice = "pull" if sample in (None, "landed") else sample
    if choice not in OPTIONS:
        raise PullError(f"run option {sample!r} is not available for this object")
    try:
        creds, session = _session(settings, spec)
        if choice == "demo_changes":
            if not creds.is_demo:
                raise PullError("records can only be changed in the demo org")
            from prism.connectors.salesforce.mock_org import demo_org

            summary = demo_org().demo_changes(spec.source.sobject)
            log(f"Demo org: {spec.source.sobject}: {len(summary['changed'])} changed ({summary['field']}), "
                f"{len(summary['added'])} added, {len(summary['deleted'])} deleted, {len(summary['touched'])} saved "
                "without a change")
            choice = "pull"
        if choice == "pull_keys":
            return [keys_snapshot(settings, spec, engine, session, force=force, business_date=business_date)]
        return pull(settings, spec, engine, session, full=choice == "pull_full" or force, force=force,
                    business_date=business_date)
    except (SalesforceAuthError, salesforce_source.SalesforceSourceError) as exc:
        raise PullError(str(exc)) from exc


def pull(settings: Settings, spec: ObjectSpec, engine, session, *, full: bool, force: bool = False,
         business_date: date | None = None) -> list[dict[str, Any]]:
    from prism.core.appflow import watermark_field
    from prism.core.jdbc_source import close_missing_keys, part_keys
    from prism.core.ledger import Ledger
    from prism.core.pipeline import SKIPPED, SUCCEEDED, RunResult, run_file
    from prism.core.run_log import log

    src = spec.source
    now = datetime.now(timezone.utc)
    wm_field = watermark_field(spec)
    window_end = window_end_for(now) if wm_field else None
    since = None if (full or not wm_field) else watermark(settings, spec)
    include_deleted = src.deletes == "query_all"
    fields = [c.source for c in spec.columns]
    soql = build_soql(spec, since=since, window_end=window_end, fields=fields)
    stem = _target_dir(settings, spec, now) / f"{src.sobject}_{src.api}_{now.strftime('%Y%m%dT%H%M%S%fZ')}"
    window = {"from": soql_datetime(since - OVERLAP) if since else None,
              "to": soql_datetime(window_end) if window_end else None}
    log(f"Salesforce: {src.sobject} from {src.system} with the {API_LABEL[src.api]}"
        + (f", {'queryAll' if include_deleted else 'query'}")
        + (f", {wm_field} after {window['from']} up to {window['to']}" if since else
           f", whole object{' up to ' + window['to'] if window['to'] else ''}"))
    paths, rows, info = extract(settings, spec, session, soql, include_deleted=include_deleted, stem=stem,
                                fields=fields)
    info.update(window=window, mode="incremental" if since else "full", rows=rows, soql=soql)
    if not paths:
        result = RunResult(batch_id=f"{spec.table_name}_{now.strftime('%Y%m%dT%H%M%S%fZ')}_nochange",
                           file=f"{src.sobject} ({API_LABEL[src.api]})", status=SKIPPED,
                           message="no records changed in the window" if since else "the object has no records",
                           rows={"file": 0}, started=now.isoformat(), finished=datetime.now(timezone.utc).isoformat(),
                           etl_business_date=(business_date or now.date()).isoformat(),
                           engine=getattr(engine, "name", ""))
        Ledger(settings.warehouse).record_run({"object": spec.object, "table": spec.table_name, **result.to_dict()})
        log(f"Salesforce: {result.message}")
        if window_end and (since or not full):  # nothing changed up to window_end: the next pull starts there
            _save_watermark(settings, spec, window_end, result.batch_id, src.api)
        d = result.to_dict()
        d["salesforce"] = info
        return [d]

    total = len(paths)
    log(f"Salesforce: {rows:,} record(s) written to landing in {total} file{'s' if total > 1 else ''}")
    snapshot_parts = total > 1 and spec.load_mode == "full_file"
    part_spec = spec.model_copy(update={"load_mode": "incremental_file"}) if snapshot_parts else spec
    keys: set[str] | None = set() if snapshot_parts else None
    out: list[dict[str, Any]] = []
    ok, loaded_any = True, False
    for i, path in enumerate(paths, start=1):
        if total > 1:
            log(f"Salesforce: loading part {i} of {total} ({path.name})")
        result = run_file(settings, part_spec, path, engine, force=force, now=now, business_date=business_date,
                          part=(i, total), keys_seen=keys)
        if result.status == SKIPPED:
            if keys is not None:
                keys.update(part_keys(settings, part_spec, path, now, business_date))
            path.unlink(missing_ok=True)  # same content as an earlier pull
        else:
            loaded_any = True
        d = result.to_dict()
        d["salesforce"] = {**info, "part": i, "parts": total}
        out.append(d)
        if result.status not in (SUCCEEDED, SKIPPED):
            ok = False
            if i < total:
                log(f"Salesforce: part {i} stopped ({result.status}); parts {i + 1} to {total} are left in landing "
                    "and not loaded", "warn")
            break
    if ok and snapshot_parts and keys is not None and loaded_any:
        closed = close_missing_keys(engine, spec, keys, now, business_date)
        out[-1]["rows"]["datalake_deleted"] = out[-1]["rows"].get("datalake_deleted", 0) + closed
        Ledger(settings.warehouse).add_run_rows(out[-1]["batch_id"], datalake_deleted=closed)
        log(f"Datalake: {closed} current version(s) closed for records missing from the full snapshot")
    if ok and window_end is not None:
        _save_watermark(settings, spec, window_end, out[-1]["batch_id"], src.api)
        log(f"Salesforce: watermark moved to {soql_datetime(window_end)}")
    return out


def keys_snapshot(settings: Settings, spec: ObjectSpec, engine, session, *, force: bool = False,
                  business_date: date | None = None) -> dict[str, Any]:
    """deletes key_compare (D107): read every Id (query, not queryAll: deleted records must be missing) and close
    the current datalake versions whose Id is gone, through the AppFlow keys snapshot's guarded apply."""
    from prism.core.appflow import apply_keys, id_column
    from prism.core.run_log import log

    if id_column(spec) is None:
        raise PullError("comparing Ids needs the key to be the Id column")
    src = spec.source
    now = datetime.now(timezone.utc)
    stem = _target_dir(settings, spec, now) / f"{src.sobject}_keys_{now.strftime('%Y%m%dT%H%M%S%fZ')}"
    log(f"Salesforce: every Id of {src.sobject} with the {API_LABEL[src.api]}")
    paths, rows, info = extract(settings, spec, session, f"SELECT Id FROM {src.sobject}", include_deleted=False,
                                stem=stem, fields=["Id"])
    if len(paths) > 1:  # one file for the guarded apply
        rows_all = [r for p in paths for r in list(csv.reader(p.open(encoding="utf-8")))[1:]]
        for p in paths:
            p.unlink(missing_ok=True)
        paths = [_write_part(stem.with_name(f"{stem.name}.csv"), ["Id"], rows_all)]
    elif not paths:
        paths = [_write_part(stem.with_name(f"{stem.name}.csv"), ["Id"], [])]
    result = apply_keys(settings, spec, paths[0], engine, now=now, business_date=business_date, force=force)
    result["salesforce"] = {**info, "rows": rows, "mode": "keys"}
    return result
