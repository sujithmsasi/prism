"""Run now for REST API objects: pull the records, keep every page in landing, load them (D176, D177).

    window     changed_since: the last loaded window's end less 10 minutes, up to 2 minutes before now
               date_range:    days_back before today, up to days_ahead after it, every run
               full:          everything, every run
    pull       page after page, saved unchanged as landing/<domain>/<system>/<object>/window=.../attempt=<n>/
    check      fewer records than the total the API gave: pull once more, then fail and load nothing
    load       each part through run_file: staging, tests, datalake
    watermark  moves to the window's end only when every part has loaded

The first run reads from initial_from in slices of 30 days, each loaded before the next is asked for. A record that
comes twice in one pull loads once, the one that changed last. `watermark_column` stays out of the record hash, so a
record touched without a change adds no version.

Deletes: `flag` closes a record that carries the deleted mark. `full_compare` closes keys a full pull no longer
returns, and refuses when that is more than 5% of the current rows or when the API returned nothing. A record missing
from a changed_since or date_range pull is never taken as deleted.
"""

from __future__ import annotations

import gzip
import json
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from prism.connectors.rest_api import ConnectionInvalid, RestApiError, RestSession
from prism.connectors.rest_api.pages import fetch_pages, window_value
from prism.connectors.rest_api.reader import new_fields, read_page, value_text, write_part
from prism.core import json_path
from prism.core.config import Settings
from prism.core.spec import ObjectSpec
from prism.core.watermarks import WatermarkStore

OVERLAP = timedelta(minutes=10)  # each window starts this long before the last one ended (D107)
SETTLE = timedelta(minutes=2)    # and ends this long before now, so a record still being saved is not missed
SLICE_DAYS = 30                  # the first load, one slice after another
PART_RECORDS = 50_000            # records loaded at a time
MAX_CLOSE_PCT = 5                # full_compare refuses to close more than this share of the current keys
RECHECK_DAYS = {"daily": 1, "weekly": 7, "monthly": 30}
RANGE = re.compile(r"^pull_range:(\d{4}-\d\d-\d\d)\.\.(\d{4}-\d\d-\d\d)$")
_sleep = time.sleep  # tests replace it so waiting takes no time


class PullError(ValueError):
    """The pull could not run; the message is safe to show."""


def is_rest(spec: ObjectSpec) -> bool:
    return spec.source.connector == "rest_api"


def watermarks(settings: Settings) -> WatermarkStore:
    return WatermarkStore(settings, "rest_api")


def forget_watermark(settings: Settings, table_name: str) -> None:
    watermarks(settings).forget(table_name)


def _utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


# Windows ----------------------------------------------------------------------------------------------------

@dataclass
class Window:
    """What one pull asks for. No start and no end: everything, with no date filter."""
    start: datetime | date | None = None
    end: datetime | date | None = None
    end_moment: datetime | None = None  # the watermark once it has loaded

    def params(self, spec: ObjectSpec) -> dict[str, Any]:
        w = spec.source.window
        if w is None or self.start is None:
            return {}
        out = {w.from_param: window_value(self.start, w.format, spec.source.time_zone)}
        if w.to_param and self.end is not None:
            end = self.end
            if not isinstance(end, datetime) and (w.format in ("iso_utc", "epoch_seconds", "epoch_millis")
                                                  or "%H" in w.format):
                end += timedelta(days=1)  # the filter takes a time: the whole last day is asked for
            out[w.to_param] = window_value(end, w.format, spec.source.time_zone)
        return out

    def label(self) -> str:
        if self.start is None:
            return "everything"
        show = lambda v: _utc(v) if isinstance(v, datetime) else v.isoformat()  # noqa: E731
        return f"{show(self.start)} to {show(self.end)}" if self.end is not None else f"from {show(self.start)}"

    def folder(self) -> str:
        def name(v: datetime | date | None) -> str:
            if v is None:
                return "all"
            return v.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ") if isinstance(v, datetime) else \
                v.strftime("%Y%m%d")

        return f"window={name(self.start)}_{name(self.end)}"


def _slices(start: date, end: datetime | date, zone: str, final: datetime) -> list[Window]:
    """30-day steps from start to end, the last one ending exactly at end. Edges touch, so no moment is left out."""
    timed = isinstance(end, datetime)
    at: datetime | date = datetime(start.year, start.month, start.day, tzinfo=ZoneInfo(zone)) if timed else start
    out = []
    while at < end:
        upto = min(at + timedelta(days=SLICE_DAYS), end)
        out.append(Window(at, upto, final if upto == end else upto if timed else None))
        at = upto
    return out or [Window(at, end, final)]


def recheck_due(spec: ObjectSpec, state: dict[str, Any], now: datetime) -> bool:
    again = spec.source.recheck
    if again is None or not state.get("window_end"):
        return False
    last = state.get("rechecked_at") or state.get("first_pull_at")
    return last is None or now - datetime.fromisoformat(last) >= timedelta(days=RECHECK_DAYS[again.every])


def plan(settings: Settings, spec: ObjectSpec, now: datetime, *, full: bool) -> list[Window]:
    """The windows this run pulls, oldest first."""
    src = spec.source
    settled = (now - SETTLE).replace(microsecond=0)
    if src.window is None or (full and src.deletes == "full_compare"):
        return [Window(end_moment=settled)]
    state = watermarks(settings).item(spec.table_name)
    last = None if full or not state else datetime.fromisoformat(state["window_end"])
    first = date.fromisoformat(src.initial_from) if src.initial_from else None
    if src.window.kind == "date_range":
        today = now.astimezone(ZoneInfo(src.time_zone)).date()
        end = today + timedelta(days=src.window.days_ahead)
        if last is None and first is not None and src.window.to_param:
            return _slices(first, end, src.time_zone, settled)
        if last is None and first is not None:
            return [Window(first, end, settled)]
        # After days without a run, the range starts from the last one, so no date is left out.
        since = min(today, last.astimezone(ZoneInfo(src.time_zone)).date()) if last is not None else today
        return [Window(since - timedelta(days=src.window.days_back), end, settled)]
    if last is not None:
        start = last - OVERLAP
        if recheck_due(spec, state, now):
            start = min(start, settled - timedelta(days=src.recheck.days))
        return [Window(start, max(settled, start), max(settled, last))]
    if first is None:
        return [Window(end_moment=settled)]
    if src.window.to_param:
        return _slices(first, settled, src.time_zone, settled)
    return [Window(datetime(first.year, first.month, first.day, tzinfo=ZoneInfo(src.time_zone)), settled, settled)]


# Run options ------------------------------------------------------------------------------------------------

def run_options(settings: Settings, spec: ObjectSpec) -> list[dict[str, Any]]:
    from prism.core import rest_source

    src = spec.source
    state = watermarks(settings).item(spec.table_name)
    out: list[dict[str, Any]] = []
    if src.window is None:
        out.append({"value": "pull", "label": "Pull everything", "hint":
                    "Records the API no longer returns are closed in the datalake" if src.deletes == "full_compare"
                    else "Reads every record. Rows that did not change add nothing"})
    else:
        if src.window.kind == "date_range":
            back, ahead = src.window.days_back, src.window.days_ahead
            hint = f"Reads {back} days back" + (f" and {ahead} days ahead" if ahead else "") + ", every run"
            if not state and src.initial_from:
                hint = f"The first pull reads from {src.initial_from}"
        elif state:
            hint = f"Records changed after {_utc(datetime.fromisoformat(state['window_end']) - OVERLAP)}"
        else:
            hint = f"The first pull reads from {src.initial_from}" if src.initial_from else \
                "The first pull reads everything"
        out.append({"value": "pull", "label": "Pull changes" if src.window.kind == "changed_since" else
                    "Pull the date range", "hint": hint})
        out.append({"value": "pull_full", "label": "Pull everything", "hint":
                    "Records the API no longer returns are closed in the datalake" if src.deletes == "full_compare"
                    else f"Reads again from {src.initial_from}" if src.initial_from else "Reads every record again"})
        out.append({"value": "pull_range", "label": "Pull a date range again", "range": True,
                    "hint": "Pick the two dates. The next normal pull is not moved" if src.window.to_param else
                    "The API takes no end date, so it reads from the first date up to now"})
    if rest_source.is_demo(settings, spec):
        out.append({"value": "demo_changes", "label": "Change records in the demo API, then pull",
                    "hint": "Three bookings changed, two added, one deleted, one saved without a change"})
    return out


def allowed(settings: Settings, spec: ObjectSpec, sample: str | None) -> bool:
    if sample in (None, "landed"):
        return True
    names = {o["value"] for o in run_options(settings, spec)}
    return sample in names - {"pull_range"} or bool(RANGE.match(sample or "") and "pull_range" in names)


# Pulling ----------------------------------------------------------------------------------------------------

@dataclass
class Pulled:
    window: Window
    folder: Path
    pages: list[dict[str, Any]] = field(default_factory=list)  # {"file", "records", "skip"}
    records: int = 0
    repeated: int = 0
    total: int | None = None
    fields: dict[str, int] = field(default_factory=dict)  # new fields -> how many records have them


def _object_dir(settings: Settings, spec: ObjectSpec) -> Path:
    return settings.landing / spec.domain / spec.source.system / spec.object


def _attempt_dir(settings: Settings, spec: ObjectSpec, window: Window) -> Path:
    base = _object_dir(settings, spec) / window.folder()
    taken = [int(m.group(1)) for p in base.glob("attempt=*") if (m := re.fullmatch(r"attempt=(\d+)", p.name))]
    folder = base / f"attempt={max(taken, default=0) + 1}"
    folder.mkdir(parents=True)
    return folder


def _pull_once(settings: Settings, spec: ObjectSpec, session: RestSession, window: Window) -> Pulled:
    src = spec.source
    out = Pulled(window, _attempt_dir(settings, spec, window))
    keys = [spec.column(k) for k in spec.key]
    order = spec.column(src.watermark_column) if src.watermark_column else None
    latest: dict[tuple[str, ...], tuple[str, dict[str, Any], int]] = {}
    for page in fetch_pages(session, src, window.params(spec)):
        name = f"page-{page.number:06d}.json.gz"
        (out.folder / name).write_bytes(gzip.compress(page.body, mtime=0))
        entry: dict[str, Any] = {"file": name, "records": len(page.records), "skip": []}
        out.pages.append(entry)
        out.records += len(page.records)
        if page.number == 1:
            out.total = page.total
        new_fields(spec, page.records, out.fields)
        for i, record in enumerate(page.records):
            key = tuple(value_text(json_path.get(record, c.source), c.type, src.time_zone) for c in keys)
            if not any(key):  # no key at all: let the key test stop the load
                continue
            at = value_text(json_path.get(record, order.source), order.type, src.time_zone) if order else ""
            before = latest.get(key)
            if before is None:
                latest[key] = (at, entry, i)
                continue
            out.repeated += 1
            if at >= before[0]:  # the same time, or none to go by: the one read last
                before[1]["skip"].append(before[2])
                latest[key] = (at, entry, i)
            else:
                entry["skip"].append(i)
    for entry in out.pages:
        entry["skip"].sort()
    return out


def pull_window(settings: Settings, spec: ObjectSpec, session: RestSession, window: Window) -> Pulled:
    """Every page of one window in landing with its manifest, or PullError with nothing to load."""
    from prism.core.run_log import log

    short = ""
    for attempt in (1, 2):
        try:
            pulled = _pull_once(settings, spec, session, window)
        except (RestApiError, ConnectionInvalid) as exc:
            raise PullError(f"REST API: {exc}. Nothing was loaded") from exc
        got = pulled.records - pulled.repeated  # one that came twice may have pushed another one out
        if pulled.total is None or got >= pulled.total:
            _write_manifest(spec, pulled)
            return pulled
        short = f"the API says there are {pulled.total:,} records, but it gave {got:,}"
        if pulled.repeated:
            short += f" different ones ({pulled.repeated:,} came twice)"
        if attempt == 1:
            log(f"REST API: {short}. A record may have changed while we were reading, so PRISM pulls once more",
                "warn")
    raise PullError(f"REST API: {short}, twice. Nothing was loaded. Check the paging settings")


def _write_manifest(spec: ObjectSpec, pulled: Pulled) -> None:
    src = spec.source
    (pulled.folder / "_manifest.json").write_text(json.dumps({
        "object": f"{spec.domain}.{spec.object}", "spec_version": spec.spec_version,
        "request": {"method": src.request.method, "path": src.request.path, "params": pulled.window.params(spec)},
        "window": pulled.window.label(), "pages": len(pulled.pages), "records": pulled.records,
        "records_repeated": pulled.repeated, "total_from_api": pulled.total, "files": pulled.pages,
    }, indent=2, default=str), encoding="utf-8")


def _parts(spec: ObjectSpec, pulled: Pulled, now: datetime, size: int) -> dict[Path, int]:
    """Part files of at most `size` records each, made of whole pages, with the records in each."""
    groups: list[list[dict[str, Any]]] = []
    counts: list[int] = []
    count = 0
    for entry in pulled.pages:
        n = entry["records"] - len(entry["skip"])
        if not n:
            continue
        if not groups or count + n > size:
            groups.append([])
            counts.append(0)
            count = 0
        groups[-1].append({"file": entry["file"], "skip": entry["skip"]})
        count += n
        counts[-1] = count
    stem = f"{spec.object}_{now.strftime('%Y%m%dT%H%M%S%fZ')}"
    return {write_part(pulled.folder / f"{stem}_part{i:05d}.json", pages, now): n
            for i, (pages, n) in enumerate(zip(groups, counts), start=1)}


def newest_records(settings: Settings, spec: ObjectSpec, limit: int) -> list[dict[str, Any]]:
    """Records from the newest pulls in landing, at most `limit`."""
    out: list[dict[str, Any]] = []
    pulls = sorted(_object_dir(settings, spec).glob("window=*/attempt=*/_manifest.json"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    for manifest in pulls:
        for page in json.loads(manifest.read_text(encoding="utf-8"))["files"]:
            out += read_page(manifest.parent / Path(page["file"]).name, spec.source.response.records_path)
            if len(out) >= limit:
                return out[:limit]
    return out


# Running ----------------------------------------------------------------------------------------------------

def _record(settings: Settings, spec: ObjectSpec, engine, status: str, message: str, now: datetime,
            business_date: date | None, rows: dict[str, int] | None = None, tag: str = "nochange") -> dict[str, Any]:
    """A run with no file of its own: nothing new, or a refused compare."""
    from prism.core.ledger import Ledger
    from prism.core.pipeline import RunResult

    result = RunResult(batch_id=f"{spec.table_name}_{now.strftime('%Y%m%dT%H%M%S%fZ')}_{tag}",
                       file=f"{spec.source.request.path} (REST API)", status=status, message=message,
                       rows=rows or {"file": 0}, started=now.isoformat(),
                       finished=datetime.now(timezone.utc).isoformat(), spec_version=spec.spec_version,
                       etl_business_date=(business_date or now.date()).isoformat(), engine=getattr(engine, "name", ""))
    Ledger(settings.warehouse).record_run({"object": spec.object, "table": spec.table_name, **result.to_dict()})
    return result.to_dict()


def run(settings: Settings, spec: ObjectSpec, engine, *, sample: str | None, force: bool = False,
        business_date: date | None = None) -> list[dict[str, Any]]:
    from prism.core import rest_source
    from prism.core.run_log import log

    choice = "pull" if sample in (None, "landed") else str(sample)
    now = datetime.now(timezone.utc)
    try:
        session = rest_source.session_for(settings, spec, sleep=_sleep)
    except (rest_source.RestSourceError, ConnectionInvalid) as exc:
        raise PullError(str(exc)) from exc
    if choice == "demo_changes":
        from prism.connectors.rest_api.mock_api import demo_api

        if not session.connection.is_demo:
            raise PullError("records can only be changed in the demo API")
        did = demo_api().change_records(now)
        log(f"Demo API: {len(did['changed'])} changed, {len(did['added'])} added, {len(did['deleted'])} deleted, "
            f"{len(did['touched'])} saved without a change. New bookings now carry a new field, {did['new_field']}")
        choice = "pull"
    picked = RANGE.match(choice)
    if picked:
        first, last = (date.fromisoformat(g) for g in picked.groups())
        if last < first:
            raise PullError("the end date is before the start date")
        windows = _range(spec, first, last)
    else:
        windows = plan(settings, spec, now, full=force or choice == "pull_full")
    out: list[dict[str, Any]] = []
    for n, window in enumerate(windows, start=1):
        log(f"REST API: {spec.source.request.method} {spec.source.request.path} from {spec.source.system}, "
            f"{window.label()}" + (f" (slice {n} of {len(windows)})" if len(windows) > 1 else ""))
        ok, results = _load_window(settings, spec, engine, session, window, now, business_date,
                                   move=not picked, last=n == len(windows))
        out += results
        if not ok:
            if n < len(windows):
                log(f"REST API: slices {n + 1} to {len(windows)} were not pulled. Run again to carry on", "warn")
            break
        now = datetime.now(timezone.utc)
    return out


def _range(spec: ObjectSpec, first: date, last: date) -> list[Window]:
    if spec.source.window.kind == "date_range":
        return [Window(first, last)]
    zone = ZoneInfo(spec.source.time_zone)
    return [Window(datetime(first.year, first.month, first.day, tzinfo=zone),
                   datetime(last.year, last.month, last.day, tzinfo=zone) + timedelta(days=1))]


def _load_window(settings: Settings, spec: ObjectSpec, engine, session: RestSession, window: Window, now: datetime,
                 business_date: date | None, *, move: bool, last: bool) -> tuple[bool, list[dict[str, Any]]]:
    from prism.core.jdbc_source import close_missing_keys, part_keys
    from prism.core.ledger import Ledger
    from prism.core.pipeline import SKIPPED, SUCCEEDED, run_file
    from prism.core.run_log import log

    pulled = pull_window(settings, spec, session, window)
    log(f"REST API: {pulled.records:,} record(s) on {len(pulled.pages):,} page(s) saved in landing"
        + (f"; {pulled.repeated:,} came twice and load once" if pulled.repeated else ""))
    info = {"window": window.label(), "pages": len(pulled.pages), "records": pulled.records,
            "repeated": pulled.repeated, "calls": session.calls, "new_fields": pulled.fields}
    compare = spec.source.deletes == "full_compare" and window.start is None
    counts = _parts(spec, pulled, now, PART_RECORDS)
    parts = list(counts)
    out: list[dict[str, Any]] = []
    if parts and spec.child_tables:
        return _load_with_tables(settings, spec, engine, pulled, counts, info, window, now, business_date,
                                 compare=compare, move=move, last=last)
    if not parts:
        message = ("the API returned no records, so nothing was compared or closed" if compare
                   else "no new records in the window" if window.start is not None else "the API has no records")
        log(f"REST API: {message}")
        out.append({**_record(settings, spec, engine, SKIPPED, message, now, business_date), "rest_api": info})
    keys: set[str] | None = set() if compare else None
    for i, path in enumerate(parts, start=1):
        if len(parts) > 1:
            log(f"REST API: loading part {i} of {len(parts)}")
        result = run_file(settings, spec, path, engine, now=now, business_date=business_date, part=(i, len(parts)),
                          keys_seen=keys)
        if keys is not None and result.status == SKIPPED:
            keys.update(part_keys(settings, spec, path, now, business_date))
        out.append({**result.to_dict(), "rest_api": {**info, "part": i, "parts": len(parts)}})
        if result.status not in (SUCCEEDED, SKIPPED):
            if i < len(parts):
                log(f"REST API: part {i} stopped, so parts {i + 1} to {len(parts)} were not loaded", "warn")
            return False, out
    if pulled.fields:
        _report_new_fields(settings, spec, pulled, out[-1]["batch_id"], now, engine)
    if compare and parts and keys is not None:
        refused = _too_many_gone(settings, spec, engine, keys)
        if refused:
            log(f"REST API: {refused}", "warn")
            out.append({**_record(settings, spec, engine, "stopped_tests_failed", refused, now, business_date,
                                  tag="compare"), "rest_api": info})
            return False, out
        closed = close_missing_keys(engine, spec, keys, now, business_date, out[-1]["batch_id"])
        out[-1]["rows"]["datalake_deleted"] = out[-1]["rows"].get("datalake_deleted", 0) + closed
        if closed:
            Ledger(settings.warehouse).add_run_rows(out[-1]["batch_id"], datalake_deleted=closed)
        log(f"Datalake: {closed} record(s) closed because the API no longer returns them")
    if move and window.end_moment is not None:
        _move(settings, spec, window, now, out[-1]["batch_id"], last)
    return True, out


def _load_with_tables(settings: Settings, spec: ObjectSpec, engine, pulled: Pulled, parts: dict[Path, int],
                      info: dict[str, Any], window: Window, now: datetime, business_date: date | None, *,
                      compare: bool, move: bool, last: bool) -> tuple[bool, list[dict[str, Any]]]:
    """The same for an object whose lists have their own tables (D179): one run for the window."""
    from prism.core import rest_tables

    ok, out = rest_tables.load_window(settings, spec, engine, list(parts), list(parts.values()), info, now,
                                      business_date, compare=compare,
                                      too_many_gone=lambda keys: _too_many_gone(settings, spec, engine, keys))
    if ok:
        if pulled.fields:
            _report_new_fields(settings, spec, pulled, out["batch_id"], now, engine)
        if move and window.end_moment is not None:
            _move(settings, spec, window, now, out["batch_id"], last)
    return ok, [out]


def _move(settings: Settings, spec: ObjectSpec, window: Window, now: datetime, batch_id: str, last: bool) -> None:
    from prism.core.run_log import log

    if spec.source.window is not None and spec.source.window.kind == "date_range" and not last:
        return  # the first load's slices: the object counts as loaded once the last one has
    store = watermarks(settings)
    before = store.item(spec.table_name)
    facts = {"first_pull_at": before.get("first_pull_at") or now.isoformat(), "batch_id": batch_id,
             "rechecked_at": now.isoformat() if recheck_due(spec, before, now) else before.get("rechecked_at")}
    store.save(spec.table_name, window.end_moment, **{k: v for k, v in facts.items() if v})
    if spec.source.window is not None and spec.source.window.kind == "changed_since":
        log(f"REST API: the next pull starts from {_utc(window.end_moment - OVERLAP)}")


def _too_many_gone(settings: Settings, spec: ObjectSpec, engine, keys: set[str]) -> str | None:
    """Why the compare is refused, or None. A missing permission or a wrong filter looks like a mass delete."""
    from prism.core.appflow import _current_keys

    current = _current_keys(settings, engine, spec)
    gone = len(current - keys)
    if gone * 100 <= len(current) * MAX_CLOSE_PCT:
        return None
    return (f"the API no longer returns {gone:,} of {len(current):,} current records, more than {MAX_CLOSE_PCT}%. "
            "PRISM closed none of them. Check that the sign-in still sees every record")


def _report_new_fields(settings: Settings, spec: ObjectSpec, pulled: Pulled, batch_id: str, now: datetime,
                       engine) -> None:
    """Fields that neither the spec nor its sample has go on the object's Schema changes tab, once each. They never
    stop a load: the raw page keeps them, and adding a column is a reviewed change."""
    from prism.core.json_source import learned
    from prism.core.ledger import Ledger
    from prism.core.run_log import log

    ledger = Ledger(settings.warehouse)
    told = {name for e in ledger.schema_events() if e.get("object") == spec.object for name in e.get("added") or []}
    told |= learned(settings, engine, spec)  # the ones in the sample were on screen: leaving one out was a choice
    fresh = {k: n for k, n in pulled.fields.items() if k not in told}
    if not fresh:
        return
    ledger.record_schema_event({
        "object": spec.object, "file": f"{spec.source.request.path} (REST API)", "batch_id": batch_id,
        "time": now.isoformat(), "added": sorted(fresh), "missing": [], "decision": "pending",
        "policy": "allow_new_columns", "engine": getattr(engine, "name", ""), "counts": fresh, "loaded": True})
    log("REST API: new field(s) not in the spec: " + ", ".join(f"{k} ({n:,} records)" for k, n in
                                                              sorted(fresh.items()))
        + ". The load went on; the raw pages keep them", "warn")
