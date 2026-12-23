"""Run now for Salesforce Pub/Sub API objects: listen to the change event channel for a short window (D121).

A local way to test Change Data Capture against a real org, for example a Developer Edition org with Account selected
in Setup > Change Data Capture: start a listen, edit a record in Salesforce, and the change loads.

    replay id (the last event loaded, kept in warehouse/_prism/salesforce_replay.json; none: start from now)
      -> subscribe to the object's channel (/data/AccountChangeEvent) for 2 or 5 minutes
      -> the record Ids each event names, last change type per Id wins:
           CREATE, UPDATE, UNDELETE (and their GAP_ forms) -> read the records again by Id through REST, write them to
             landing as one CSV part and load it through run_file (SCD2 by SystemModstamp)
           DELETE, GAP_DELETE, or an Id the read no longer returns -> close the current datalake version
           GAP_OVERFLOW (too many changes to send one by one) -> a warning to pull the whole object
      -> the replay id moves only when the load succeeded

Reading the records again, rather than applying each event's fields, keeps one code path for full and partial
images and needs no decoding of Salesforce's changed-field bitmaps; it costs one REST call per 200 changed records.
LUMEN's subscriber in AWS applies events as D107 designs. The gRPC libraries are an optional extra (pubsub.py).
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from prism.core.config import Settings
from prism.core.spec import ObjectSpec

LISTEN_SECONDS = {"listen": 120, "listen_5": 300}
OPTIONS = ("listen", "listen_5", "pull_full", "demo_listen")
ID_CHUNK = 200  # Ids per `Id IN (...)` read
SALESFORCE_ID = re.compile(r"^[A-Za-z0-9]{15,18}$")


class ListenError(ValueError):
    """The listen could not run; the message is safe to show."""


def is_pubsub(spec: ObjectSpec) -> bool:
    return spec.source.connector == "salesforce" and spec.source.api == "pubsub_api"


# Replay ids -------------------------------------------------------------------------------------------------------

def _state_path(settings: Settings) -> Path:
    return settings.warehouse / "_prism" / "salesforce_replay.json"


def _read_state(settings: Settings) -> dict[str, Any]:
    path = _state_path(settings)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def replay_id(settings: Settings, spec: ObjectSpec) -> bytes | None:
    from prism.connectors.salesforce.pubsub import decode_replay

    item = _read_state(settings).get(spec.table_name)
    return decode_replay(item["replay_id"]) if item else None


def _save_replay(settings: Settings, spec: ObjectSpec, value: bytes | None, batch_id: str) -> None:
    from prism.connectors.salesforce.pubsub import encode_replay

    if not value:
        return
    state = _read_state(settings)
    state[spec.table_name] = {"replay_id": encode_replay(value), "batch_id": batch_id, "channel": spec.source.channel,
                              "saved": datetime.now(timezone.utc).isoformat()}
    path = _state_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def forget_replay(settings: Settings, table_name: str) -> None:
    state = _read_state(settings)
    if state.pop(table_name, None) is not None:
        _state_path(settings).write_text(json.dumps(state, indent=2), encoding="utf-8")


# Run options ------------------------------------------------------------------------------------------------------

def run_options(settings: Settings, spec: ObjectSpec) -> list[dict[str, str]]:
    from prism.core.salesforce_pull import _is_demo

    hint = ("Starts after the last event loaded (Salesforce keeps events for 3 days); edit records in Salesforce "
            "while it listens" if replay_id(settings, spec) else
            "Starts now: edit records in Salesforce while it listens")
    out = [{"value": "listen", "label": "Listen for changes for 2 minutes", "hint": hint},
           {"value": "listen_5", "label": "Listen for changes for 5 minutes", "hint": hint},
           {"value": "pull_full", "label": "Pull the whole object with the REST API",
            "hint": "The initial load: run it once, then listen for changes"}]
    if _is_demo(settings, spec):
        out.append({"value": "demo_listen", "label": "Change records in the demo org while listening",
                    "hint": "Three records changed, two added, one deleted and one saved without a change"})
    return out


def options(settings: Settings, spec: ObjectSpec) -> set[str]:
    return {o["value"] for o in run_options(settings, spec)}


# Running ----------------------------------------------------------------------------------------------------------

def org_id(session) -> str:
    """The org's Id (00D...), which the Pub/Sub API takes as the tenant id."""
    records = [r for page in session.query_pages("SELECT Id FROM Organization") for r in page]
    if not records:
        raise ListenError("could not read the org's Id (SELECT Id FROM Organization returned nothing)")
    return str(records[0]["Id"])


def subscriber_for(settings: Settings, creds, session):
    """The demo org's stand-in, or a gRPC subscriber with the session's access token."""
    if creds.is_demo:
        from prism.connectors.salesforce.mock_org import demo_org

        return demo_org().subscriber()
    from prism.connectors.salesforce.pubsub import DEFAULT_ENDPOINT, GrpcSubscriber

    token = session.token()
    endpoint = str(settings.salesforce.get("pubsub_endpoint") or DEFAULT_ENDPOINT)
    return GrpcSubscriber(token.access_token, token.instance_url, org_id(session), endpoint=endpoint)


def run(settings: Settings, spec: ObjectSpec, engine, *, sample: str | None, force: bool = False,
        business_date: date | None = None) -> list[dict[str, Any]]:
    from prism.connectors.salesforce import SalesforceAuthError, SalesforceError
    from prism.connectors.salesforce.pubsub import PubSubError
    from prism.core import salesforce_pull, salesforce_source
    from prism.core.run_log import log

    choice = "listen" if sample in (None, "landed") else sample
    if choice not in OPTIONS:
        raise ListenError(f"run option {sample!r} is not available for this object")
    src = spec.source
    try:
        creds, session = salesforce_pull._session(settings, spec)
        if choice == "pull_full":  # the initial load D107 gives Pub/Sub objects, here through REST
            rest = spec.model_copy(update={"source": src.model_copy(update={"api": "rest_api", "deletes": None})})
            return salesforce_pull.pull(settings, rest, engine, session, full=True, force=force,
                                        business_date=business_date)
        start = replay_id(settings, spec)
        seconds = float(LISTEN_SECONDS.get(choice, 0))
        if choice == "demo_listen":
            if not creds.is_demo:
                raise ListenError("records can only be changed in the demo org")
            from prism.connectors.salesforce.mock_org import demo_org

            org = demo_org()
            org.records(src.sobject)
            tip = org.tip()
            if start is None or len(start) != len(tip) or start > tip:  # the demo org starts afresh with the app
                start = tip
            summary = org.demo_changes(src.sobject)
            log(f"Demo org: {src.sobject}: {len(summary['changed'])} changed, {len(summary['added'])} added, "
                f"{len(summary['deleted'])} deleted, {len(summary['touched'])} saved without a change")
        sub = subscriber_for(settings, creds, session)
        log(f"Pub/Sub: listening to {src.channel}" + (f" for {int(seconds)} seconds" if seconds else "")
            + (", after the last event loaded" if start else ", from now"))
        try:
            heard = sub.listen(str(src.channel), start, seconds)
        finally:
            close = getattr(sub, "close", None)
            if close:
                close()
        log(f"Pub/Sub: {len(heard.events)} change event(s) in {heard.seconds:.0f} seconds")
        return apply(settings, spec, engine, session, heard, force=force, business_date=business_date)
    except (SalesforceAuthError, SalesforceError, PubSubError, salesforce_source.SalesforceSourceError) as exc:
        raise ListenError(str(exc)) from exc


def final_changes(events) -> tuple[dict[str, str], bool, dict[str, int]]:
    """Each record Id's last change ("upsert" or "delete"), whether a gap overflow arrived, and counts by type."""
    from prism.connectors.salesforce.pubsub import DELETE_TYPES, OVERFLOW_TYPE, UPSERT_TYPES

    last: dict[str, str] = {}
    counts: dict[str, int] = {}
    overflow = False
    for e in events:
        counts[e.change_type] = counts.get(e.change_type, 0) + 1
        if e.change_type == OVERFLOW_TYPE:
            overflow = True
            continue
        kind = "delete" if e.change_type in DELETE_TYPES else "upsert" if e.change_type in UPSERT_TYPES else None
        for rid in e.record_ids:
            if kind and SALESFORCE_ID.match(rid):
                last[rid] = kind
    return last, overflow, counts


def apply(settings: Settings, spec: ObjectSpec, engine, session, heard, *, force: bool = False,
          business_date: date | None = None) -> list[dict[str, Any]]:
    from prism.core.appflow import _current_keys, id_column
    from prism.core.jdbc_source import close_missing_keys
    from prism.core.ledger import Ledger
    from prism.core.pipeline import SKIPPED, SUCCEEDED, RunResult, run_file
    from prism.core.run_log import log
    from prism.core.salesforce_pull import _target_dir, _write_part, rest_value
    from prism.core.staging import key_hash

    src = spec.source
    idc = id_column(spec)
    if idc is None:
        raise ListenError("listening needs the key to be the Id column")
    now = datetime.now(timezone.utc)
    last, overflow, counts = final_changes(heard.events)
    info = {"api": "pubsub_api", "channel": src.channel, "events": len(heard.events), "by_type": counts,
            "seconds": round(heard.seconds, 1), "records": len(last)}
    if overflow:
        log("Pub/Sub: Salesforce sent a gap overflow (too many changes to send one by one); pull the whole object "
            "to catch up", "warn")
        info["overflow"] = True
    out: list[dict[str, Any]] = []
    upserts = [rid for rid, kind in last.items() if kind == "upsert"]
    deletes = {rid for rid, kind in last.items() if kind == "delete"}
    if upserts:
        fields = [c.source for c in spec.columns]
        rows: list[list[str]] = []
        seen: set[str] = set()
        for i in range(0, len(upserts), ID_CHUNK):
            chunk = upserts[i:i + ID_CHUNK]
            soql = (f"SELECT {', '.join(fields)} FROM {src.sobject} WHERE Id IN ("
                    + ", ".join(f"'{rid}'" for rid in chunk) + ")")
            for page in session.query_pages(soql):
                for r in page:
                    seen.add(str(r.get("Id")))
                    rows.append([rest_value(r.get(f)) for f in fields])
        gone = {rid for rid in upserts if rid not in seen and rid[:15] not in {s[:15] for s in seen}}
        deletes |= gone  # changed, then deleted before the read
        if rows:
            path = _write_part(_target_dir(settings, spec, now) / f"{src.sobject}_pubsub_{now.strftime('%Y%m%dT%H%M%S%fZ')}.csv",
                               fields, rows)
            log(f"Pub/Sub: read {len(rows)} changed record(s) again by Id and wrote {path.name}")
            result = run_file(settings, spec, path, engine, force=force, now=now, business_date=business_date)
            d = result.to_dict()
            d["salesforce"] = info
            out.append(d)
            if result.status not in (SUCCEEDED, SKIPPED):
                return out  # the replay id stays: the next listen hears these events again
    if deletes:
        current = _current_keys(settings, engine, spec)
        doomed = {key_hash(spec, {idc: rid}) for rid in deletes} & current
        batch_id = out[-1]["batch_id"] if out else f"{spec.table_name}_{now.strftime('%Y%m%dT%H%M%S%fZ')}_deletes"
        closed = close_missing_keys(engine, spec, current - doomed, now, business_date, batch_id) if doomed else 0
        log(f"Pub/Sub: {closed} deleted record(s) closed in the datalake")
        if out:
            out[-1]["rows"]["datalake_deleted"] = out[-1]["rows"].get("datalake_deleted", 0) + closed
            Ledger(settings.warehouse).add_run_rows(out[-1]["batch_id"], datalake_deleted=closed)
        else:
            result = RunResult(batch_id=batch_id,
                               file=f"{src.channel} (deletes)", status=SUCCEEDED,
                               message=f"{closed} deleted record(s) closed", rows={"file": 0, "datalake_deleted": closed},
                               started=now.isoformat(), finished=datetime.now(timezone.utc).isoformat(),
                               etl_business_date=(business_date or now.date()).isoformat(),
                               engine=getattr(engine, "name", ""))
            Ledger(settings.warehouse).record_run({"object": spec.object, "table": spec.table_name, **result.to_dict()})
            d = result.to_dict()
            d["salesforce"] = info
            out.append(d)
    if not out:
        result = RunResult(batch_id=f"{spec.table_name}_{now.strftime('%Y%m%dT%H%M%S%fZ')}_noevents",
                           file=str(src.channel), status=SKIPPED, message="no change events in the window",
                           rows={"file": 0}, started=now.isoformat(), finished=datetime.now(timezone.utc).isoformat(),
                           etl_business_date=(business_date or now.date()).isoformat(),
                           engine=getattr(engine, "name", ""))
        Ledger(settings.warehouse).record_run({"object": spec.object, "table": spec.table_name, **result.to_dict()})
        d = result.to_dict()
        d["salesforce"] = info
        out.append(d)
    _save_replay(settings, spec, heard.latest_replay_id or (heard.events[-1].replay_id if heard.events else None),
                 out[-1]["batch_id"])
    return out
