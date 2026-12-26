"""Read and run domains and objects for front ends (FastAPI now, the MCP server later).

Everything the UI shows comes from here: domain and object specs on disk, runs, test results and
schema events from the ledger (D20), and table previews from the engine.
"""

from __future__ import annotations

import gc
import logging
import re
import shutil
import threading
from contextlib import contextmanager, nullcontext, suppress
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

from pydantic import ValidationError

from prism.core import (change_list, domain_store, freshness, json_path, lifecycle, local_systems, onboard,
                        standard_columns)
from prism.core.config import Settings
from prism.core.ledger import Ledger
from prism.core.spec import DomainSpec, ObjectSpec
from prism.core.spec_io import dump_object_spec, load_domain_spec, load_object_spec

_log = logging.getLogger("prism")

LAYERS = ("staging", "datalake", "base")
DOMAIN_FILE = "_domain.yaml"
PREVIEW_LIMIT = 50

# Synthetic sample files the UI can land and run with one click (local/dev only).
SAMPLES = {
    "clean": "Clean batch: loads and reconciles",
    "resent": "Same batch re-sent, rows shuffled: base skips every duplicate",
    "extra_column": "Batch with an extra column: stopped and flagged before the lake",
    "bad_data": "Bad currency and a missing batch number: stopped at staging",
}

# The local engine is single-user: SQLite catalog setup and table creation race under parallel requests,
# so engine sessions, runs and resets take turns.
_run_lock = threading.RLock()


class NotFound(LookupError):
    """A domain, object, layer or sample that does not exist."""


class NotRunnable(ValueError):
    """The object's connector cannot run in the prototype yet (kafka, salesforce)."""


ENGINES = ("local", "spark")


class EngineUnavailable(RuntimeError):
    """The chosen engine cannot start here (Spark without Java, for example); the message says what to install."""


def resolve_engine(settings: Settings, engine: str | None = None) -> str:
    name = (engine or settings.engine or "local").lower()
    if name in ("local_iceberg", "pyiceberg"):
        name = "local"
    if name in ("spark_iceberg", "pyspark"):
        name = "spark"
    if name not in ENGINES:
        raise ValueError(f"unknown engine {engine!r}; use one of {list(ENGINES)}")
    return name


def make_engine(settings: Settings, engine: str | None = None):
    """The local PyIceberg engine (default, no Java) or the Spark engine (D64)."""
    if resolve_engine(settings, engine) == "spark":
        from prism.engine.spark_iceberg import SparkIcebergEngine, SparkUnavailable

        try:
            return SparkIcebergEngine(settings)
        except SparkUnavailable as exc:
            raise EngineUnavailable(f"Spark engine not available: {exc}") from exc
    from prism.engine.local_iceberg import LocalIcebergEngine

    return LocalIcebergEngine(settings)


def engine_options(settings: Settings) -> list[dict[str, Any]]:
    """The engines Run now can offer, with whether each can start here and why not (no JVM is started)."""
    from prism.engine.spark_iceberg import spark_status

    spark = spark_status(settings)
    default = resolve_engine(settings)
    return [
        {"value": "local", "label": "Local (PyIceberg)", "available": True, "reason": "",
         "default": default == "local"},
        {"value": "spark", "label": "Spark (PySpark + Iceberg MERGE)", "available": spark["available"],
         "reason": spark["reason"], "default": default == "spark",
         "detail": (f"PySpark {spark['pyspark']}, Java {spark['java']}, Iceberg runtime {spark.get('iceberg_runtime')}"
                    + (f". Note: {spark['note']}" if spark.get("note") else "")) if spark["available"] else ""},
    ]


@contextmanager
def engine_session(settings: Settings, engine: str | None = None) -> Iterator[Any]:
    with _run_lock:
        engine = make_engine(settings, engine)
        try:
            yield engine
        finally:
            close = getattr(engine, "close", None)
            if close:
                close()


ENGINE_NAMES = {"local": "local_iceberg", "spark": "spark_iceberg"}


def health(settings: Settings) -> dict[str, str]:
    """The server answers and which engine runs by default; opens no engine, so it never waits for a run."""
    return {"status": "ok", "engine": ENGINE_NAMES[resolve_engine(settings)]}


def warm_up() -> threading.Thread:
    """Import the local engine's libraries (PyIceberg, SQLAlchemy, PyArrow) on a background thread when the server
    starts. They take seconds to load the first time on a busy laptop; otherwise the first page that shows row
    counts pays for it, and requests that arrive meanwhile wait on the import lock."""
    def load() -> None:
        try:
            import prism.engine.local_iceberg  # noqa: F401
        except Exception as exc:  # noqa: BLE001 - the first page that needs it reports the real error
            _log.debug("warm-up import failed: %s", exc)

    thread = threading.Thread(target=load, name="prism-warm-up", daemon=True)
    thread.start()
    return thread


@contextmanager
def count_session(settings: Settings) -> Iterator[Any]:
    """Row counts for pages. With the local engine they are read without the run lock and without creating or
    evolving tables (D125), so a page does not wait for a run. The Spark engine shares one session, so its counts
    still go through engine_session."""
    if resolve_engine(settings) != "local":
        with engine_session(settings) as engine:
            yield engine
        return
    from prism.engine.local_iceberg import LocalTableCounts

    counts = LocalTableCounts(settings)
    try:
        yield counts
    finally:
        counts.close()


# Specs on disk -----------------------------------------------------------------------------------

@contextmanager
def no_run(busy: Exception) -> Iterator[None]:
    """Hold the run lock for a change that must not happen during a load; raise `busy` when a load is running."""
    if not _run_lock.acquire(timeout=1):
        raise busy
    try:
        yield
    finally:
        _run_lock.release()


def list_domains(settings: Settings) -> list[dict[str, Any]]:
    """Repo domains and domains created from the UI (D46)."""
    out = []
    for name, path in domain_store.domain_files(settings).items():
        spec = local_systems.merge(settings, load_domain_spec(path))
        objects = list(_object_paths(settings, spec.domain))
        out.append({**spec.model_dump(mode="json"), "object_count": len(objects), "objects": objects,
                    "origin": domain_store.origin(settings, name)})
    return out


def load_domain(settings: Settings, domain: str) -> DomainSpec:
    path = domain_store.domain_files(settings).get(domain) if _safe_name(domain) else None
    if path is None:
        raise NotFound(f"domain {domain!r} not found")
    from prism.core import local_overrides

    spec = load_domain_spec(path)
    if domain_store.origin(settings, domain) == "repo":  # seeded systems deleted or renamed in this workspace (D76)
        systems = local_overrides.apply_to_systems(settings, domain, spec.source_systems)
        details = local_overrides.load(settings, domain)["details"]
        spec = DomainSpec.model_validate({**spec.model_dump(mode="json"),
                                          "source_systems": [s.model_dump(mode="json") for s in systems], **details})
    return local_systems.merge(settings, spec)  # plus systems added from the UI (D49)


def _safe_name(value: str) -> bool:
    return bool(re.fullmatch(r"[a-z][a-z0-9_]*", value))


def baseline_paths(settings: Settings, domain: str, strict: bool = False) -> dict[str, Path]:
    """Repo spec file per object, in either layout: specs/<domain>/<object>.yaml or
    specs/<domain>/<system>/<object>.yaml (D42). Object names are unique per domain."""
    folder = settings.specs / domain
    paths: dict[str, Path] = {}
    for p in sorted(folder.glob("*.yaml")) + sorted(folder.glob("*/*.yaml")):
        if p.name.startswith("_") or p.parent.name.startswith("_") or p.parent.name in ("models", "run_groups", "workflows", "codes"):
            continue  # models/ (D50), run_groups/ (D91) and workflows/ (D117) hold other specs, not source objects
        if p.stem in paths:  # one bad copy must not take every page down (D72): keep the first, say so
            if strict:
                raise ValueError(f"object {domain}.{p.stem} is defined twice: {paths[p.stem]} and {p}")
            _log.warning("object %s.%s is defined twice: %s and %s; using the first", domain, p.stem, paths[p.stem], p)
            continue
        paths[p.stem] = p
    if not strict:  # seeded objects deleted in this workspace (D76)
        from prism.core import local_overrides

        for name in local_overrides.load(settings, domain)["hidden_objects"]:
            paths.pop(name, None)
    return paths


def _object_paths(settings: Settings, domain: str) -> dict[str, Path]:
    """Live spec file per object: the latest version published from the UI, else the repo baseline."""
    paths = baseline_paths(settings, domain)
    for name in paths:
        latest = lifecycle.latest_published_path(settings, domain, name)
        if latest:
            paths[name] = latest
    for name, path in lifecycle.published_objects(settings, domain).items():
        paths.setdefault(name, path)
    return dict(sorted(paths.items()))


def live_specs(settings: Settings, domain: str) -> list[ObjectSpec]:
    """Every live object spec of a domain that can be read. A spec file that no longer parses (edited or half
    deleted by hand) is left out with a warning in the server log instead of failing every page (D72)."""
    out = []
    for name, path in _object_paths(settings, domain).items():
        try:
            out.append(load_object_spec(path))
        except Exception as exc:  # noqa: BLE001 - YAML or validation error, or the file went away meanwhile
            _log.warning("object %s.%s skipped: %s cannot be read: %s", domain, name, path, exc)
    return out


def load_object(settings: Settings, domain: str, obj: str) -> ObjectSpec:
    load_domain(settings, domain)
    path = _object_paths(settings, domain).get(obj) if _safe_name(obj) else None
    if path is None:
        raise NotFound(f"object {domain}.{obj} not found")
    return load_object_spec(path)


def load_table_spec(settings: Settings, domain: str, ref: str) -> ObjectSpec:
    """The spec behind a table name: an object, or a child table of a JSON object such as customer_address (D178)."""
    try:
        return load_object(settings, domain, ref)
    except NotFound:
        parent, name = _child_table(settings, domain, ref)
        if parent is None:
            raise
        return parent.child_spec(name)


def live_tables(settings: Settings, domain: str) -> list[ObjectSpec]:
    """Every object of the domain, each followed by its child tables."""
    return [t for spec in live_specs(settings, domain) for t in (spec, *spec.child_specs())]


def table_owner(settings: Settings, domain: str, ref: str) -> str:
    """The object a table belongs to: itself, or the object whose child table it is."""
    parent, _ = _child_table(settings, domain, ref)
    return parent.object if parent is not None else ref


def _child_table(settings: Settings, domain: str, ref: str) -> tuple[ObjectSpec | None, str]:
    for spec in live_specs(settings, domain):
        for child in spec.child_tables:
            if ref == f"{spec.object}_{child.name}":
                return spec, child.name
    return None, ""


def _check_table_names(settings: Settings, domain: str, spec: ObjectSpec | None, obj: str) -> None:
    """A child table takes the name <object>_<child>, so no object may have that name, and the other way round."""
    others = {s.object: s for s in live_specs(settings, domain) if s.object != obj}
    for child in spec.child_specs() if spec else []:
        if child.object in others:
            raise lifecycle.LifecycleError(f"{domain} already has an object named {child.object}. Give the child "
                                           "table another name")
    if spec is not None:
        _check_change_list_names(spec, others.values(), lambda t: change_list.has_table(settings, t))
    parent, child_name = _child_table(settings, domain, obj)
    if parent is not None and parent.object != obj:
        raise lifecycle.LifecycleError(f"{obj} is already the {child_name} table of {parent.object}. Pick another "
                                       "name")


def _check_change_list_names(spec: ObjectSpec, others: Iterable[ObjectSpec], kept: Callable[[str], bool]) -> None:
    """The change list of a table is named <table>_changes (D187), so no other table may have that name. `kept` says
    whether a table has a change list from before: it stays when the list is turned off."""
    tables = {t.table_name: t for s in (spec, *others) for t in (s, *s.child_specs())}
    for table, t in tables.items():
        other = tables.get(change_list.table_name(table))
        if other is not None and (t.datalake.change_list or kept(table)):
            raise lifecycle.LifecycleError(f"The change list of {t.object} and the table of {other.object} would have "
                                           f"the same name, datalake.{other.table_name}. Give one of them another "
                                           "name")


def object_yaml(settings: Settings, domain: str, obj: str) -> str:
    load_object(settings, domain, obj)
    return _object_paths(settings, domain)[obj].read_text(encoding="utf-8")


# Runs, tests and schema events -------------------------------------------------------------------

def runs_for(settings: Settings, spec: ObjectSpec, all_runs: list[dict[str, Any]] | None = None
             ) -> list[dict[str, Any]]:
    """Runs of one object, newest first. Pass all_runs to reuse one ledger read across many objects."""
    source = Ledger(settings.warehouse).runs() if all_runs is None else all_runs
    runs = [r for r in source if r.get("table") == spec.table_name]
    return sorted(runs, key=lambda r: r.get("started", ""), reverse=True)


def runs_with_groups(settings: Settings, spec: ObjectSpec) -> list[dict[str, Any]]:
    """An object's runs, each marked with the run group run it belonged to, if any (D91)."""
    from prism.core import run_groups

    groups = run_groups.batch_groups(settings, spec.domain)
    return [{**r, **({"run_group": groups[r["batch_id"]]} if r.get("batch_id") in groups else {})}
            for r in runs_for(settings, spec)]


def schema_events_for(settings: Settings, spec: ObjectSpec, all_events: list[dict[str, Any]] | None = None
                      ) -> list[dict[str, Any]]:
    """The object's schema change flags, newest first, each with the actions it offers (D106)."""
    source = Ledger(settings.warehouse).schema_events() if all_events is None else all_events
    events = [dict(e) for e in source if e.get("object") == spec.object]
    landed: set[str] | None = None
    for e in events:
        pending = e.get("decision") == "pending"
        missing_only = bool(e.get("missing")) and not e.get("added")
        problem = _blank_problem(spec, e.get("missing") or []) if pending and missing_only else None
        if pending and missing_only and problem is None:
            landed = {f.name for f in landed_files(settings, spec)} if landed is None else landed
            if e.get("file") not in landed:
                problem = f"{e.get('file')} is no longer in landing; land it again to load it"
        e["actions"] = {"load_with_blanks": pending and missing_only and problem is None,
                        "review": pending and bool(e.get("added")), "dismiss": pending}
        e["actions_note"] = problem or ""
    return sorted(events, key=lambda e: e.get("time", ""), reverse=True)


def _blank_problem(spec: ObjectSpec, missing: list[str]) -> str | None:
    from prism.core.pipeline import blank_problem

    return blank_problem(spec, missing)


def earlier_layouts(settings: Settings, spec: ObjectSpec) -> list[tuple[int, set[str]]]:
    """Source columns of every published version older than the live spec: the repo baseline and the versions
    published from the UI, oldest first (D106)."""
    out: dict[int, set[str]] = {}
    baseline = baseline_paths(settings, spec.domain).get(spec.object)
    if baseline is not None:
        old = load_object_spec(baseline)
        out[old.spec_version] = {c.source for c in old.columns}
    for v in lifecycle.published_versions(settings, spec.domain, spec.object):
        if v["version"] < spec.spec_version:
            out[v["version"]] = {c.source for c in lifecycle.load_published(v["path"]).columns}
    return sorted((v, cols) for v, cols in out.items() if v < spec.spec_version)


def older_specs(settings: Settings, spec: ObjectSpec) -> list[ObjectSpec]:
    """Every published version of an object before the live one: the repo baseline and those published from the UI."""
    baseline = baseline_paths(settings, spec.domain).get(spec.object)
    out = [load_object_spec(baseline)] if baseline is not None else []
    out += [lifecycle.load_published(v["path"]) for v in lifecycle.published_versions(settings, spec.domain, spec.object)]
    return [s for s in out if s.spec_version < spec.spec_version]


def _pending_event(settings: Settings, spec: ObjectSpec, batch_id: str) -> dict[str, Any]:
    event = next((e for e in schema_events_for(settings, spec) if e.get("batch_id") == batch_id), None)
    if event is None:
        raise NotFound(f"schema event {batch_id!r} not found")
    if event.get("decision") != "pending":
        raise lifecycle.LifecycleError(f"this schema change was already decided: {event.get('decision')}")
    return event


def load_with_blanks(settings: Settings, domain: str, obj: str, batch_id: str) -> dict[str, Any]:
    """Load the file a flag stopped, with the columns it lacks left blank (D106). Only that file: the same
    layout arriving again is flagged again. Refused when a missing column is required or in the key. A file whose
    content already loaded under an older spec version is loaded again (a reprocess), not skipped."""
    from prism.core import run_log
    from prism.core.pipeline import run_file

    spec = load_object(settings, domain, obj)
    event = _pending_event(settings, spec, batch_id)
    if event.get("added"):
        raise lifecycle.LifecycleError(f"{event['file']} has new columns; review it in the spec editor instead")
    if not event["actions"]["load_with_blanks"]:
        raise lifecycle.LifecycleError(f"cannot load {event['file']} with blanks: {event['actions_note']}")
    path = [f for f in landed_files(settings, spec) if f.name == event["file"]][-1]
    with run_log.capture(None), _run_lock:
        run_log.log(f"Load with blanks: {spec.domain}.{spec.object} {path.name}")
        engine = event.get("engine") or None
        with engine_session(settings, engine) as eng:
            # force: the flag means the file never loaded with the live spec, even when the same content loaded
            # before with an older one (a reprocess raised the flag); skipping it as already loaded would leave
            # the flag open with no way to act on it (D108).
            results = [run_file(settings, spec, path, eng, accept_missing=True, force=True).to_dict()]
    return _with_live_marts(settings, spec, results, engine)[0]


def _with_live_marts(settings: Settings, spec: ObjectSpec, results: list[dict[str, Any]], engine: str | None
                     ) -> list[dict[str, Any]]:
    """After a load, with the engine closed and the lock free: run the live marts behind it (D211). The last result names
    them."""
    from prism.core import live_model

    ran = live_model.after_loads(settings, spec.domain, {spec.object: results}, engine)
    return [*results[:-1], {**results[-1], "live_marts": ran}] if ran else results


def dismiss_schema_event(settings: Settings, domain: str, obj: str, batch_id: str) -> dict[str, Any]:
    """Close a flag without loading its file or changing the spec (D106)."""
    spec = load_object(settings, domain, obj)
    _pending_event(settings, spec, batch_id)
    Ledger(settings.warehouse).update_schema_event(batch_id, decision="dismissed",
                                                   dismissed_at=datetime.now(timezone.utc).isoformat())
    return next(e for e in schema_events_for(settings, spec) if e.get("batch_id") == batch_id)


def test_summary(run: dict[str, Any] | None) -> dict[str, int]:
    checks = (run or {}).get("checks", [])
    statuses = [c.get("status") for c in checks]
    return {
        "total": len(checks),
        "passed": statuses.count("pass"),
        "failed": statuses.count("FAIL"),
        "warned": statuses.count("warn"),
    }


# jdbc extracts to landing, then runs like a file (D49); cdc files (D61); JSON files are split first (D178)
RUNNABLE_CONNECTORS = {"file_csv", "file_json", "jdbc", "cdc"}


def runs_locally(spec: ObjectSpec) -> bool:
    """Whether Run now works for this object: files, JDBC and CDC objects, Salesforce objects copied by AppFlow,
    whose flow output is simulated locally (D112), and Salesforce Bulk API and REST API objects, whose records are
    pulled from the org (D120), and Salesforce Pub/Sub API objects, which listen to their channel for a short
    window (D121), and REST API objects, whose pages are pulled from the API or the demo API (D177)."""
    from prism.core import appflow, salesforce_pubsub, salesforce_pull

    return (spec.source.connector in (*RUNNABLE_CONNECTORS, "rest_api") or appflow.is_appflow(spec)
            or salesforce_pull.is_pullable(spec) or salesforce_pubsub.is_pubsub(spec))


FAILED_STATUSES = {"stopped_tests_failed", "stopped_empty_file", "failed"}
OK_STATUSES = {"succeeded", "skipped_already_loaded", "waiting_in_staging"}


def object_health(last_run: dict[str, Any] | None, open_alerts: int, has_draft: bool) -> str:
    """failed, schema_change, draft, healthy or never_run, worst first (drives the health dots)."""
    status = (last_run or {}).get("status")
    if status in FAILED_STATUSES:
        return "failed"
    if open_alerts:
        return "schema_change"
    if has_draft:
        return "draft"
    if status in OK_STATUSES:
        return "healthy"
    return "never_run"


def source_details(spec: ObjectSpec) -> dict[str, Any]:
    """Connector-specific fields of the source block, for tables and headers (D41)."""
    src = spec.source
    if src.connector == "jdbc":
        return {"source_schema": src.source_schema, "source_table": src.source_table, "extract": src.extract,
                "watermark_column": src.watermark_column}
    if src.connector == "kafka":
        return {"topic": src.topic, "value_format": src.value_format, "start_from": src.start_from}
    if src.connector == "salesforce":
        out = {"api": src.api, "sobject": src.sobject, "extract": src.extract,
               "watermark_column": src.watermark_column, "flow_name": src.flow_name, "channel": src.channel}
        if src.api == "appflow":
            from prism.core import appflow

            af = src.appflow_options
            out.update(flow=af.flow, trigger=af.trigger, schedule=af.schedule,
                       landing_prefix=appflow.landing_prefix(spec), flow_names=appflow.flow_names(spec))
        return out
    if src.connector == "rest_api":
        return {"path": src.request.path, "extract": src.extract, "paging": src.paging.style,
                "watermark_column": src.watermark_column, "deletes": src.deletes,
                "child_tables": [t.name for t in spec.child_tables]}
    out = {"location": src.location, "file_pattern": src.file_pattern}
    if src.connector == "cdc":
        out.update(op_column=src.op_column, sequence_column=src.sequence_column)
    if src.connector == "file_json":
        out.update(records_path=src.records_path, child_tables=[t.name for t in spec.child_tables])
    return out


def object_summary(settings: Settings, spec: ObjectSpec, engine=None, *, all_runs=None, all_events=None,
                   drafts: set[str] | None = None) -> dict[str, Any]:
    runs = runs_for(settings, spec, all_runs)
    last = runs[0] if runs else None
    last_tested = next((r for r in runs if r.get("checks")), None)
    events = schema_events_for(settings, spec, all_events)
    base_rows = datalake_rows = 0
    if runs:  # a never-run object has no tables yet; counting would create them

        def _counts(e) -> tuple[int, int]:
            dl = e.count_current(spec, "datalake")
            return (e.count(spec, "base") if spec.base.enabled else 0), dl

        if engine is None:
            with count_session(settings) as owned:
                base_rows, datalake_rows = _counts(owned)
        else:
            base_rows, datalake_rows = _counts(engine)
    open_alerts = sum(1 for e in events if e.get("decision") == "pending")
    has_draft = (spec.object in drafts) if drafts is not None else \
        lifecycle.open_draft(settings, spec.domain, spec.object) is not None
    return {
        "domain": spec.domain,
        "object": spec.object,
        "description": spec.description,
        "owner": spec.owner,
        "system": spec.source.system,
        "connector": spec.source.connector,
        "source": source_details(spec),
        "group": spec.group,
        "tags": spec.tags,
        "runnable": runs_locally(spec),
        "freshness_tier": spec.freshness_tier,
        "refresh": freshness.effective(settings, spec.freshness_tier, spec.refresh),
        "load_mode": spec.load_mode,
        "history": spec.base.history,
        "base_enabled": spec.base.enabled,
        "table_name": spec.table_name,
        "column_count": len(spec.columns),
        "child_tables": _child_summaries(settings, spec, bool(runs), engine),
        "key": spec.key,
        "spec_version": spec.spec_version,
        "last_run": _run_brief(last),
        "tests": test_summary(last_tested),
        "open_alerts": open_alerts,
        "open_draft": has_draft,
        "health": object_health(last, open_alerts, has_draft),
        "base_rows": base_rows,
        "datalake_rows": datalake_rows,
    }


def _child_summaries(settings: Settings, spec: ObjectSpec, has_run: bool, engine) -> list[dict[str, Any]]:
    """The child tables of a JSON object, each with its current rows (D178)."""
    if not spec.child_tables:
        return []
    with nullcontext(engine) if engine is not None or not has_run else count_session(settings) as e:
        return [{"name": t.name, "object": c.object, "path": t.path, "description": t.description, "key": t.key,
                 "column_count": len(t.columns), "table_name": c.table_name,
                 "datalake_rows": e.count_current(c, "datalake") if has_run else 0}
                for t, c in zip(spec.child_tables, spec.child_specs())]


def _run_brief(run: dict[str, Any] | None) -> dict[str, Any] | None:
    if not run:
        return None
    return {k: run.get(k) for k in ("batch_id", "file", "status", "message", "started", "finished", "rows")}


def object_summaries(settings: Settings, domain: str, *, system: str | None = None,
                     counts: bool = True) -> list[dict[str, Any]]:
    """Summaries of every object in a domain (or of one source system), reading the ledger and drafts once.

    counts=False leaves the row counts at 0 and opens no tables: for callers that only need health (sidebar)."""
    ledger = Ledger(settings.warehouse)
    specs = [s for s in live_specs(settings, domain) if system is None or s.source.system == system]
    runs_by_table: dict[str, list[dict[str, Any]]] = {}
    for r in ledger.runs():
        runs_by_table.setdefault(r.get("table"), []).append(r)
    events_by_object: dict[str, list[dict[str, Any]]] = {}
    for e in ledger.schema_events():
        events_by_object.setdefault(e.get("object"), []).append(e)
    drafts = {d["object"] for d in lifecycle.list_drafts(settings, domain, open_only=True)}
    out = []

    def summary(s: ObjectSpec, engine) -> dict[str, Any]:
        return object_summary(settings, s, engine, all_runs=runs_by_table.get(s.table_name, []),
                              all_events=events_by_object.get(s.object, []), drafts=drafts)

    if not counts or not specs:
        out = [summary(s, _NoTables()) for s in specs]
    else:
        with count_session(settings) as engine:
            for s in specs:
                try:
                    out.append(summary(s, engine))
                except Exception as exc:  # noqa: BLE001 - a broken table of one object must not fail the page (D72)
                    _log.warning("object %s.%s: summary without table counts: %s", s.domain, s.object, exc)
                    out.append(summary(s, _NoTables()))
    from prism.core.system_methods import object_method

    try:
        systems = {s.name: s for s in load_domain(settings, domain).source_systems}
    except NotFound:
        systems = {}
    for o in out:  # the method as the system page filters on it: file_csv, jdbc, cdc_qlik, cdc_aws_dms... (D104)
        o["method"] = object_method(systems.get(o["system"]), o["connector"])
    return out


class _NoTables:
    """Stands in for an engine whose tables of one object cannot be read: counts are 0."""

    def count(self, spec: ObjectSpec, layer: str) -> int:
        return 0

    def count_current(self, spec: ObjectSpec, layer: str = "datalake") -> int:
        return 0


def domain_overview(settings: Settings, domain: str) -> dict[str, Any]:
    spec = load_domain(settings, domain)
    return {**spec.model_dump(mode="json"), "objects": object_summaries(settings, domain)}


def object_detail(settings: Settings, domain: str, obj: str) -> dict[str, Any]:
    spec = load_object(settings, domain, obj)
    return {
        "summary": object_summary(settings, spec),
        "rename": rename_check(settings, domain, obj),
        "delete": delete_check(settings, domain, obj),
        "spec": spec.model_dump(mode="json"),
        "yaml": object_yaml(settings, domain, obj),
        "versions": object_versions(settings, domain, obj),
        "open_draft": lifecycle.open_draft(settings, domain, obj),
        "run_group": _run_group_of(settings, domain, obj),
    }


def object_versions(settings: Settings, domain: str, obj: str) -> list[dict[str, Any]]:
    """Version history, newest first: the repo baseline plus versions published from the UI."""
    out = []
    baseline = baseline_paths(settings, domain).get(obj)
    if baseline is not None:
        out.append({"version": load_object_spec(baseline).spec_version, "source": "repo",
                    "published_at": None, "approved_by": None, "change": None})
    for v in lifecycle.published_versions(settings, domain, obj):
        out.append({"version": v["version"], "source": "ui", "published_at": v.get("published_at"),
                    "approved_by": v.get("approved_by"), "change": v.get("change")})
    return sorted(out, key=lambda v: v["version"], reverse=True)


# Drafts: thin wrappers that pass the live spec to the lifecycle -----------------------------------

def start_draft(settings: Settings, domain: str, obj: str, source_event: str | None = None) -> dict[str, Any]:
    load_domain(settings, domain)
    existing = lifecycle.open_draft(settings, domain, obj) if _safe_name(obj) else None
    if existing and source_event and existing.get("source_event") == source_event:
        return existing  # reopening the draft this flag made, even an empty one from before D106 (it offers Discard)
    if source_event:
        event = next((e for e in schema_events_for(settings, load_object(settings, domain, obj))
                      if e.get("batch_id") == source_event), None)
        if event is not None and not event.get("added"):  # nothing to add: never open an empty draft (D106)
            raise lifecycle.LifecycleError(
                f"{event.get('file')} has no new columns, only missing ones "
                f"({', '.join(event.get('missing') or [])}), so there is nothing to add to the spec. Press Load "
                "with blanks or Dismiss on the Schema changes tab. Or edit the spec if those columns are gone for "
                "good.")
    if existing and source_event and _untouched(existing) and existing.get("source_event") != source_event:
        # The editor was opened and left without edits; reviewing a schema change replaces that draft.
        lifecycle.discard_draft(settings, existing["id"], release=False)  # the new draft keeps the lock (D171)
        existing = None
    if existing:
        return existing
    spec = load_object(settings, domain, obj)
    if source_event:
        event = next((e for e in schema_events_for(settings, spec) if e.get("batch_id") == source_event), None)
        if event is None:
            raise NotFound(f"schema event {source_event!r} not found")
        data = draft_from_schema_event(settings, spec, event)
        return lifecycle.create_draft(settings, domain, obj, data, spec, source="schema_change",
                                      source_event=source_event)
    return lifecycle.create_draft(settings, domain, obj, spec.model_dump(mode="json"), spec)


def _untouched(draft: dict[str, Any]) -> bool:
    """An unapproved edit draft that still equals the live spec."""
    return (draft.get("status") == lifecycle.DRAFT and draft.get("source") == "edit"
            and (draft.get("change") or {}).get("kind") == "none")


def _draft_target(settings: Settings, draft_id: str) -> tuple[dict[str, Any], ObjectSpec | None]:
    try:
        draft = lifecycle.get_draft(settings, draft_id)
    except LookupError as exc:
        raise NotFound(str(exc)) from exc
    try:
        live = load_object(settings, draft["domain"], draft["object"])
    except NotFound:
        live = None  # a new object onboarded from the UI
    return draft, live


def get_draft(settings: Settings, draft_id: str) -> dict[str, Any]:
    draft, live = _draft_target(settings, draft_id)
    out = dict(draft)
    check = preview_spec(draft["spec"], live, settings)
    out["yaml"] = check["yaml"]
    out["live_yaml"] = dump_object_spec(live) if live else ""
    out["review"] = _ai_review_items(settings, draft, live)
    return out


def _ai_review_items(settings: Settings, draft: dict[str, Any], live: ObjectSpec | None
                     ) -> list[dict[str, Any]] | None:
    """What a person checks before approving an AI draft (D153), from the draft as it is now, and the REST API
    settings Try it has not proved (D177). None for other drafts, and for a draft that does not validate yet (the
    editor shows its errors first)."""
    from prism.core import ai_review

    if draft.get("drafter") != "ai" and not draft.get("rest_checks"):
        return None
    try:
        spec = ObjectSpec.model_validate(draft["spec"])
    except ValidationError:
        return None
    items = ai_review.spec_checklist(spec, live) if draft.get("drafter") == "ai" else []
    if draft.get("rest_checks"):
        from prism.core import rest_source

        items += rest_source.open_items(settings, draft, spec)
    return items or None


def save_draft(settings: Settings, draft_id: str, spec_data: dict[str, Any]) -> dict[str, Any]:
    draft, live = _draft_target(settings, draft_id)
    for field in ("domain", "object"):
        if field in spec_data and spec_data[field] != draft[field]:
            raise lifecycle.LifecycleError(
                f"the {field} name cannot change in a draft; use Rename object instead (D45)")
    lifecycle.save_draft(settings, draft_id, spec_data, live)
    return get_draft(settings, draft_id)


def approve_draft(settings: Settings, draft_id: str, confirm_breaking: bool = False,
                  checked: list[str] | None = None, confirm_unseen: bool = False) -> dict[str, Any]:
    """Approve a draft. An AI draft needs every item of its check list ticked (`checked`, the item ids) (D153). A
    new column that no file has needs confirm_unseen: the source will send it (D190)."""
    from prism.core import ai_review

    _, live = _draft_target(settings, draft_id)

    def review(draft: dict[str, Any]) -> dict[str, Any] | None:
        extra = _unseen_confirmed(settings, draft, live, confirm_unseen)
        items = _ai_review_items(settings, draft, live)
        if not items:
            return extra
        try:
            ticked = ai_review.require_ticks(items, checked)
        except ai_review.ReviewNotDone as exc:
            raise lifecycle.LifecycleError(str(exc)) from exc
        return {**extra, "review_checked": {"by": lifecycle.approver_name(), "items": ticked}}

    draft = lifecycle.get_draft(settings, draft_id)
    try:
        _check_table_names(settings, draft["domain"], ObjectSpec.model_validate(draft["spec"]), draft["object"])
    except ValidationError:
        pass  # approving says what is wrong with the spec
    lifecycle.approve_draft(settings, draft_id, live, confirm_breaking=confirm_breaking, before=review)
    return get_draft(settings, draft_id)


def _unseen_confirmed(settings: Settings, draft: dict[str, Any], live: ObjectSpec | None,
                      confirmed: bool) -> dict[str, Any]:
    """Refuse new columns that no file has, unless confirmed; the draft keeps who did it (D190)."""
    try:
        unseen = unseen_columns(settings, ObjectSpec.model_validate(draft["spec"]), live)
    except ValidationError:
        return {}  # approving says what is wrong with the spec
    if unseen and not confirmed:
        sources = ", ".join(u["source"] for u in unseen)
        names = ", ".join(u["name"] for u in unseen)
        raise lifecycle.LifecycleError(
            f"No file PRISM has seen contains {sources}, so {names} would stay blank. Remove it, or confirm that the "
            "source will send it.")
    return {"unseen_confirmed": {"by": lifecycle.approver_name(), "columns": [u["name"] for u in unseen]}
            if unseen else None}


def publish_draft(settings: Settings, draft_id: str) -> dict[str, Any]:
    _, live = _draft_target(settings, draft_id)
    with _run_lock:
        lifecycle.publish_draft(settings, draft_id, live)
    return get_draft(settings, draft_id)


def discard_draft(settings: Settings, draft_id: str) -> dict[str, Any]:
    _draft_target(settings, draft_id)
    lifecycle.discard_draft(settings, draft_id)
    return get_draft(settings, draft_id)


# Data preview ------------------------------------------------------------------------------------

def _json_value(value: Any) -> Any:
    """Keep amounts exact (Decimal as text), and timestamps as ISO strings. A browser rounds whole numbers over 2**53, such as
    a surrogate key (D216), so these go as text too."""
    if isinstance(value, int) and abs(value) >= 2**53:
        return str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def preview(settings: Settings, spec: ObjectSpec, layer: str, limit: int = PREVIEW_LIMIT,
            engine: str | None = None) -> dict[str, Any]:
    if layer not in LAYERS:
        raise NotFound(f"layer {layer!r} not found; use one of {list(LAYERS)}")
    limit = max(1, min(limit, PREVIEW_LIMIT))
    if resolve_engine(settings, engine) == "spark":  # tables the Spark engine wrote, read without a JVM (D64)
        from prism.engine.spark_iceberg import read_spark_table

        try:
            found = read_spark_table(settings, spec, layer, limit)
        except Exception as exc:  # noqa: BLE001 - files of the table deleted by hand: show it empty (D72)
            _log.warning("Spark table %s.%s cannot be read: %s", layer, spec.table_name, exc)
            found = None
        columns, rows, total = found if found else ([], [], 0)
        return {"layer": layer, "table": f"{layer}.{spec.table_name}", "engine": "spark", "columns": columns,
                "rows": [{k: _json_value(v) for k, v in r.items()} for r in rows], "total": total}
    with engine_session(settings) as engine:
        columns = [f.name for f in engine.table(spec, layer).schema().fields]
        rows = engine.read_table(spec, layer, limit=limit)
        total = engine.count(spec, layer)
    return {
        "layer": layer,
        "table": f"{layer}.{spec.table_name}",
        "columns": columns,
        "rows": [{k: _json_value(v) for k, v in r.items()} for r in rows],
        "total": total,
    }


def row_counts(settings: Settings, spec: ObjectSpec, layer: str, engine: str | None = None) -> dict[str, int]:
    """Rows of the object's own table and of each child table, in one layer, as the chosen engine wrote them: the
    totals preview() shows (closed versions too), for the table list on the Data tab. A table that is not made yet
    has 0 rows; one that cannot be read is left out, so the list shows its name without a number."""
    if layer not in LAYERS:
        raise NotFound(f"layer {layer!r} not found; use one of {list(LAYERS)}")
    from prism.engine.local_iceberg import LocalTableCounts
    from prism.engine.spark_iceberg import count_spark_layer

    spark = resolve_engine(settings, engine) == "spark"
    local = LocalTableCounts(settings)
    out = {}
    try:
        for table in (spec, *spec.child_specs()):
            try:
                out[table.object] = (count_spark_layer(settings, layer, table.table_name) if spark
                                     else local.count(table, layer))
            except Exception as exc:  # noqa: BLE001 - files of one table deleted by hand must not hide the others
                _log.warning("Table %s.%s cannot be counted: %s", layer, table.table_name, exc)
    finally:
        local.close()
    return out


def run_control_for(settings: Settings, spec: ObjectSpec) -> list[dict[str, Any]]:
    """The object's runs from the run control, newest first, each with its layer counts and controls (D64)."""
    from prism.core.run_control import RunControl, object_key

    rc = RunControl(settings.warehouse)
    key = object_key(spec)
    runs = [r for r in rc.runs() if r["object_key"] == key]
    audits = [a for a in rc.table("table_audit") if a["object_id"] in {r["object_id"] for r in runs}]
    controls = [c for c in rc.table("control_result") if c["object_id"] in {r["object_id"] for r in runs}]
    for r in runs:
        r["audit"] = [a for a in audits if a["run_id"] == r["run_id"]]
        r["controls"] = [c for c in controls if c["run_id"] == r["run_id"]]
    return list(reversed(runs))


# Running -----------------------------------------------------------------------------------------

def landed_files(settings: Settings, spec: ObjectSpec) -> list[Path]:
    from prism.core import appflow

    if appflow.is_appflow(spec):  # the flows' executions, keys snapshots left out (D112)
        return [p for kind, p in appflow.executions_in_landing(settings, spec) if kind != "keys"]
    if spec.source.connector not in ("file_csv", "file_json", "cdc"):
        return []
    location = Path(spec.source.location)
    if location.parts and location.parts[0] == "landing":
        location = Path(*location.parts[1:])
    from prism.connectors.file_csv.connector import run_order

    return run_order(spec, list((settings.landing / location).rglob(spec.source.file_pattern)))


QLIK_SAMPLES = {  # synthetic Qlik Replicate change files for cdc objects (D61)
    "qlik_initial": "Day 1: eight payments inserted",
    "qlik_changes": "Day 2: updates with before-images, one payment settled in two steps, a delete and two inserts",
}

DMS_SAMPLES = {  # synthetic AWS DMS files for cdc objects of an aws_dms system (D98): label, description
    "dms_full_load": ("DMS file 1: Full load", "LOAD00000001.csv: six transfers, no header row and no Op column"),
    "dms_changes": ("DMS file 2: Changes", "Day 2: three updates (one transfer twice), a delete and two inserts"),
    "dms_full_load_parquet": ("DMS file 1: Full load (Parquet)", "LOAD00000001.parquet: the same six transfers"),
    "dms_changes_parquet": ("DMS file 2: Changes (Parquet)", "The day 2 changes as Parquet"),
}


def _dms_format(sample: str) -> str:
    return "parquet" if sample.endswith("_parquet") else "csv"


def cdc_tool(settings: Settings, spec: ObjectSpec) -> str | None:
    """The CDC tool of a cdc object's source system (qlik when the system does not say)."""
    if spec.source.connector != "cdc":
        return None
    try:
        systems = {s.name: s for s in load_domain(settings, spec.domain).source_systems}
    except Exception:  # noqa: BLE001 - an object outside a known domain still runs as a Qlik-style feed
        return "qlik"
    method = systems[spec.source.system].method("cdc") if spec.source.system in systems else None
    return (method.cdc_tool if method else None) or "qlik"


MDM_SAMPLES = {  # synthetic customer master exports for JSON objects (D178): label, description
    "mdm_day1": ("Day 1: full export", "300 records: 294 customers and 6 companies, which the spec leaves out"),
    "mdm_day2": ("Day 2: small changes", "The same records with a few changed, 1 deleted, 2 new and 1 new attribute"),
    "mdm_large": ("Large file: about 200 MB", "11,000 records in one long list, to see the file split into parts"),
}
MDM_LARGE_BYTES = 200_000_000

FIXTURE_FILES = {
    "clean": "settlement_detail_report_batch_101.csv",
    "resent": "settlement_detail_report_batch_101_resent.csv",
    "extra_column": "settlement_detail_report_batch_102.csv",
    "bad_data": "settlement_detail_report_batch_103.csv",
}


def run_options(settings: Settings, spec: ObjectSpec) -> list[dict[str, str]]:
    """What Run now can use for this object: landed files, matching synthetic samples, matching uploads."""
    import fnmatch

    if spec.source.connector == "jdbc":
        from prism.core import jdbc_source

        return jdbc_source.run_options(settings, spec)
    if spec.source.connector == "salesforce":
        from prism.core import appflow, salesforce_pubsub, salesforce_pull

        if salesforce_pull.is_pullable(spec):
            return salesforce_pull.run_options(settings, spec)
        if salesforce_pubsub.is_pubsub(spec):
            return salesforce_pubsub.run_options(settings, spec)
        return appflow.run_options(spec) if appflow.is_appflow(spec) else []
    if spec.source.connector == "rest_api":
        from prism.core import rest_pull

        return rest_pull.run_options(settings, spec)
    if spec.source.connector not in RUNNABLE_CONNECTORS:
        return []
    pattern = spec.source.file_pattern
    out = [{"value": "landed", "label": "Files already in landing",
            "hint": "Every file in landing; loaded files are skipped unless you reprocess"}]
    if spec.source.connector == "cdc" and cdc_tool(settings, spec) == "aws_dms":
        from data.synthetic.dms_cdc import FILES as DMS_FILES

        for name, (label, description) in DMS_SAMPLES.items():
            stem, fmt = name.removeprefix("dms_").removesuffix("_parquet"), _dms_format(name)
            if fnmatch.fnmatch(f"{DMS_FILES[stem]}.{fmt}", pattern):
                out.append({"value": name, "label": label, "hint": description})
    elif spec.source.connector == "cdc":
        from data.synthetic.qlik_cdc import FILES as QLIK_FILES

        for i, (name, description) in enumerate(QLIK_SAMPLES.items(), start=1):
            if fnmatch.fnmatch(QLIK_FILES[name.removeprefix("qlik_")], pattern):
                out.append({"value": name, "label": f"Qlik file {i}: {name.removeprefix('qlik_').capitalize()}",
                            "hint": description})
    elif spec.source.connector == "file_json" and spec.source.system == "customer_mdm":
        for name, (label, description) in MDM_SAMPLES.items():
            if fnmatch.fnmatch(_mdm_file(name), pattern):
                out.append({"value": name, "label": label, "hint": description})
    n = 0
    for name, description in SAMPLES.items() if spec.source.connector == "file_csv" else ():
        if fnmatch.fnmatch(FIXTURE_FILES[name], pattern):
            n += 1
            out.append({"value": name, "label": f"Sample {n}: {name.replace('_', ' ').capitalize()}",
                        "hint": description})
    for s in onboard.list_samples(settings):
        if fnmatch.fnmatch(s["name"], pattern) and not s.get("partial"):
            out.append({"value": f"upload:{s['id']}", "label": f"Uploaded: {s['name']}",
                        "hint": f"Uploaded {s['uploaded'][:16].replace('T', ' ')} UTC"})
    return out


def _mdm_file(sample: str) -> str:
    from data.synthetic.mdm_json import FILES as MDM_FILES

    return MDM_FILES.get(sample.removeprefix("mdm_"), "customers_large_20261222.json")


def run_object(settings: Settings, spec: ObjectSpec, *, sample: str | None = None,
               force: bool = False, business_date: date | None = None,
               engine: str | None = None, log_id: str | None = None, to: str | None = None) -> list[dict[str, Any]]:
    """Run now. With a sample, land that synthetic file first and run it; otherwise run every landed file.

    Files already loaded are skipped by the pipeline unless force is set. A jdbc object extracts its table
    to landing first (sample "extract_full" ignores the incremental watermark). business_date is the run's
    etl_business_date (default today, UTC); an earlier date is a backfill. engine picks local (default) or
    spark (D64); Spark that cannot start raises EngineUnavailable before anything is landed. log_id collects
    the run's progress lines for the live log (D65). to "staging" stops after the staging tests, and the rows wait there (D212).
    """
    from prism.core import run_log, waiting

    if to not in (None, "datalake", "staging"):
        raise ValueError(f"to is {to!r}; use datalake or staging")
    if to == "staging":
        waiting.check(spec, force=force, sample=sample)

    if not runs_locally(spec):
        raise NotRunnable(f"Run is not available yet for {spec.source.connector} objects; "
                          "file, JSON, JDBC, CDC, Salesforce and REST API objects run here")
    if spec.source.connector == "salesforce":
        from prism.core import appflow, salesforce_pubsub, salesforce_pull

        allowed = (salesforce_pull.options(settings, spec) if salesforce_pull.is_pullable(spec)
                   else salesforce_pubsub.options(settings, spec) if salesforce_pubsub.is_pubsub(spec)
                   else appflow.samples(spec))
        if sample not in (None, "landed") and sample not in allowed:
            raise NotFound(f"run option {sample!r} not found; use one of {sorted(allowed)}")
    if spec.source.connector == "rest_api":
        from prism.core import rest_pull

        if not rest_pull.allowed(settings, spec, sample):
            raise NotFound(f"run option {sample!r} not found")
    if spec.source.connector == "jdbc" and sample not in (None, "extract", "extract_full"):
        raise NotFound(f"run option {sample!r} not found; use extract or extract_full")
    with run_log.capture(log_id), _run_lock:
        run_log.log(f"Run now: {spec.domain}.{spec.object} on the {resolve_engine(settings, engine)} engine")
        with engine_session(settings, engine) as eng:
            monitor = getattr(eng, "monitor", None)
            with (monitor() if monitor else nullcontext()):
                results = _run_with(settings, spec, eng, sample=sample, force=force, business_date=business_date,
                                    staging_only=to == "staging")
    return _with_live_marts(settings, spec, results, engine)


def waiting_batches(settings: Settings, spec: ObjectSpec, engine: str | None = None) -> dict[str, Any]:
    """For the object page: whether a load can stop at staging, and the rows that wait there now (D212)."""
    from prism.core import waiting

    found = waiting.batches(settings, spec, ENGINE_NAMES[resolve_engine(settings, engine)])
    reason = waiting.why_not(spec)
    return {"can_wait": reason is None, "reason": reason, "rows": sum(b["rows"] for b in found),
            "since": found[0]["staged_at"] if found else None,
            "batches": [{k: b[k] for k in ("batch_id", "file", "rows", "etl_business_date", "staged_at")} for b in found]}


def load_waiting(settings: Settings, spec: ObjectSpec, engine: str | None = None, log_id: str | None = None) -> list[dict[str, Any]]:
    """Take the rows that wait in staging to the datalake, oldest batch first (D212). One result for each batch."""
    from prism.core import pipeline, run_log

    with run_log.capture(log_id), _run_lock:
        run_log.log(f"Load the waiting rows: {spec.domain}.{spec.object} on the {resolve_engine(settings, engine)} engine")
        with engine_session(settings, engine) as eng:
            monitor = getattr(eng, "monitor", None)
            with (monitor() if monitor else nullcontext()):
                results = [r.to_dict() for r in pipeline.load_waiting(settings, spec, eng)]
    return _with_live_marts(settings, spec, results, engine)


def _run_with(settings: Settings, spec: ObjectSpec, eng, *, sample: str | None, force: bool,
              business_date: date | None, staging_only: bool = False) -> list[dict[str, Any]]:
    from prism.connectors.file_csv import land_file
    from prism.core.pipeline import load_waiting, run_file

    if spec.source.connector == "jdbc":
        from prism.core import jdbc_source, waiting

        # Before the extract: one that finds no changed rows writes no file, and the waiting rows must load then too (D212).
        first = [] if staging_only else [r.to_dict() for r in load_waiting(settings, spec, eng)]
        if first and waiting.batches(settings, spec, eng.name):
            return first  # one did not load, and newer rows must not go before it
        return first + jdbc_source.run_extract(settings, spec, eng, full=sample == "extract_full", force=force,
                                               business_date=business_date, staging_only=staging_only)
    if spec.source.connector == "salesforce":
        from prism.core import appflow, salesforce_pubsub, salesforce_pull

        if salesforce_pull.is_pullable(spec):
            return salesforce_pull.run(settings, spec, eng, sample=sample, force=force, business_date=business_date)
        if salesforce_pubsub.is_pubsub(spec):
            return salesforce_pubsub.run(settings, spec, eng, sample=sample, force=force, business_date=business_date)
        return appflow.run(settings, spec, eng, sample=sample, force=force, business_date=business_date)
    if spec.source.connector == "rest_api":
        from prism.core import rest_pull

        return rest_pull.run(settings, spec, eng, sample=sample, force=force, business_date=business_date)
    if sample is not None:
        files = [land_file(settings, spec, sample_file(settings, sample))]
    else:
        files = landed_files(settings, spec)
    if spec.is_json:
        from prism.core import json_source

        return json_source.run(settings, spec, eng, files, force=force, business_date=business_date)
    return [run_file(settings, spec, f, eng, force=force, business_date=business_date, staging_only=staging_only).to_dict()
            for f in files]


def run_log_for(settings: Settings, spec: ObjectSpec, batch_id: str) -> dict[str, Any]:
    """The saved progress log of one run (D65)."""
    from prism.core import run_log

    if not any(r.get("batch_id") == batch_id for r in runs_for(settings, spec)):
        raise NotFound(f"run {batch_id!r} not found")
    lines = run_log.saved(settings.warehouse, batch_id)
    return {"batch_id": batch_id, "lines": lines or [], "saved": lines is not None}


def sample_file(settings: Settings, name: str) -> Path:
    if name.startswith("upload:"):
        try:
            return Path(onboard.get_sample(settings, name.removeprefix("upload:"))["path"])
        except LookupError as exc:
            raise NotFound(str(exc)) from exc
    if name in MDM_SAMPLES:
        from data.synthetic.mdm_json import write_files as write_mdm_files, write_mdm

        out = settings.root / "data" / "synthetic" / "out" / "mdm_json"
        if name != "mdm_large":
            return write_mdm_files(out)[name.removeprefix("mdm_")]
        large = out / _mdm_file(name)
        if not large.exists():
            write_mdm(large, 10**9, extra=60, layout="array", max_bytes=MDM_LARGE_BYTES)
        return large
    if name in DMS_SAMPLES:
        from data.synthetic.dms_cdc import write_files as write_dms

        fmt = _dms_format(name)
        out = settings.root / "data" / "synthetic" / "out" / f"dms_cdc_{fmt}"
        return write_dms(out, fmt)[name.removeprefix("dms_").removesuffix("_parquet")]
    if name in QLIK_SAMPLES:
        from data.synthetic.qlik_cdc import write_files

        return write_files(settings.root / "data" / "synthetic" / "out" / "qlik_cdc")[name.removeprefix("qlik_")]
    if name not in SAMPLES:
        raise NotFound(f"sample {name!r} not found; use one of "
                       f"{[*SAMPLES, *QLIK_SAMPLES, *DMS_SAMPLES, *MDM_SAMPLES]}")
    from data.synthetic.generate import write_fixtures

    return write_fixtures(settings.root / "data" / "synthetic" / "out")[name]


def reset_local_data(settings: Settings) -> list[str]:
    """Delete landing and warehouse, only when both are inside the repo folder. Returns files that could not be
    deleted (on Windows a file another process holds open, such as the Spark log while the JVM runs); everything
    else is gone, and the app starts clean from what is left (D72)."""
    for path in (settings.landing, settings.warehouse):
        resolved = path.resolve()
        if settings.root.resolve() not in resolved.parents:
            raise PermissionError(f"refusing to delete {resolved}: it is outside the repo; reset it by hand")
    left: list[str] = []

    def keep_going(func, name, exc) -> None:  # one locked file must not stop the reset halfway
        import os
        import stat

        try:
            os.chmod(name, stat.S_IWRITE)
            func(name)
        except Exception:  # noqa: BLE001
            left.append(str(name))

    with _run_lock:
        try:  # Spark holds its tables' files and its log open: stop it first
            import sys

            spark_mod = sys.modules.get("prism.engine.spark_iceberg")
            if spark_mod is not None:
                spark_mod.stop_session()
        except Exception:  # noqa: BLE001 - the reset goes on; locked files are reported
            pass
        gc.collect()  # drop any catalog connections still open, so Windows can delete catalog.db
        import sys as _sys

        on_error = {"onexc": keep_going} if _sys.version_info >= (3, 12) else {"onerror": keep_going}
        for path in (settings.landing, settings.warehouse):
            if path.exists():
                shutil.rmtree(path.resolve(), **on_error)
    if left:
        _log.warning("reset left %d file(s) another process holds open: %s", len(left), left[:5])
    return left


# Spec editor preview -----------------------------------------------------------------------------

def preview_spec(data: dict[str, Any], published: ObjectSpec | None = None,
                 settings: Settings | None = None) -> dict[str, Any]:
    """Validate an edited spec and return the canonical YAML, or errors with field paths.

    With the published spec, also label the change as none, compatible or breaking (D16). With settings, also check
    that no source column has the name of a column PRISM adds (D182), list new columns no file has (D190), and list the
    models that use a column the change takes away, renames or gives another type (D193).
    """
    try:
        spec = ObjectSpec.model_validate(data)
    except ValidationError as exc:
        errors = [{"loc": [str(p) for p in e["loc"]], "msg": e["msg"].removeprefix("Value error, ")}
                  for e in exc.errors()]
        return {"valid": False, "errors": errors, "yaml": None, "change": None}
    if settings is not None and (taken := standard_columns.clash(settings, spec)):
        return {"valid": False, "errors": [{"loc": ["columns"], "msg": taken}], "yaml": None, "change": None}
    change = classify_change(published, spec) if published is not None else None
    unseen = unseen_columns(settings, spec, published) if settings is not None else []
    impact: list[dict[str, Any]] = []
    if settings is not None and published is not None and change["kind"] == "breaking":
        from prism.core import lineage  # it imports this module

        impact = lineage.impact(settings, published, spec)
    return {"valid": True, "errors": [], "yaml": dump_object_spec(spec), "change": change, "unseen": unseen,
            "impact": impact}


HEADERS_CHECKED = 50  # newest files whose header is looked at


def unseen_columns(settings: Settings, spec: ObjectSpec, published: ObjectSpec | None) -> list[dict[str, str]]:
    """Columns new to the live spec whose header is in no file PRISM has (D190). PRISM only copies what a file
    has, and files in the layout of an older version load with the newer columns blank (D106), so such a column
    would stay blank and nothing would say so. Only CSV objects: a database refuses a column it does not have, and
    a new object's first file is flagged when it lacks one."""
    if published is None or spec.source.connector != "file_csv":
        return []
    known = {c.source for c in published.columns}
    left = {c.source: c.name for c in spec.columns if c.source not in known}
    if left:
        from prism.connectors.file_csv.connector import read_header

        for path in reversed(landed_files(settings, published)[-HEADERS_CHECKED:]):
            try:
                header = read_header(path)
            except (OSError, UnicodeDecodeError):  # a file that cannot be read proves nothing
                continue
            for h in header:
                left.pop(h, None)
            if not left:
                break
    return [{"name": name, "source": source} for source, name in left.items()]


def classify_change(old: ObjectSpec, new: ObjectSpec) -> dict[str, Any]:
    """Compatible: new optional column, tests, descriptions, owner. Breaking: anything that changes data in base."""
    breaking: list[str] = []
    compatible: list[str] = []
    _column_changes(old.columns, new.columns, "", breaking, compatible, new.key)
    _child_table_changes(old, new, breaking, compatible)
    if any(" to the datalake" in line for line in (*breaking, *compatible)):
        (breaking or compatible).append("rows already in the datalake keep their values, and the next load adds a new "
                                        "version of each row it brings")
    if old.key != new.key:
        breaking.append("key changed")
    if old.datalake.history != new.datalake.history:
        breaking.append(f"datalake history {old.datalake.history} -> {new.datalake.history}")
    if old.datalake.change_list != new.datalake.change_list:
        compatible.append("change list turned " + ("on" if new.datalake.change_list else "off"))
    if (before := old.datalake.table_format) != (after := new.datalake.table_format):
        if after > before:
            breaking.append(f"Iceberg table format {before} -> {after}: the tables cannot go back, and the normal Athena "
                            "engine cannot read them any more")
        else:
            compatible.append(f"Iceberg table format {before} -> {after} for new tables; a table that has {before} keeps it")
    if old.base.history != new.base.history and new.base.enabled:
        breaking.append(f"history {old.base.history} -> {new.base.history}")
    if old.base.enabled != new.base.enabled:
        compatible.append("1:1 base table turned " + ("on" if new.base.enabled else "off"))
    if old.tests != new.tests:
        compatible.append("tests changed")
    if old.day_check != new.day_check:
        compatible.append("end of day check changed")
    if new.is_json and any(getattr(old.source, f, None) != getattr(new.source, f)
                             for f in ("records_path", "keep", "values")):
        breaking.append("which records or values are read from the file changed")
    rest = {"columns", "key", "datalake", "base", "tests", "child_tables", "day_check"}
    if old.model_dump(exclude=rest) != new.model_dump(exclude=rest) or old.base.dedupe != new.base.dedupe \
            or old.base.description != new.base.description:
        compatible.append("basics, source or base settings changed")
    kind = "breaking" if breaking else "compatible" if compatible else "none"
    return {"kind": kind, "breaking": breaking, "compatible": compatible}


def _child_table_changes(old: ObjectSpec, new: ObjectSpec, breaking: list[str], compatible: list[str]) -> None:
    """Child tables of a JSON object (D178): a new one is compatible, a removed or re-keyed one is breaking."""
    before, after = ({t.name: t for t in s.child_tables} for s in (old, new))
    for name in sorted(before.keys() - after.keys()):
        breaking.append(f"child table {name} removed or renamed")
    for name in sorted(after.keys() - before.keys()):
        compatible.append(f"new child table {name}")
    for name in sorted(before.keys() & after.keys()):
        a, b = before[name], after[name]
        _column_changes(a.columns, b.columns, f"child table {name}: ", breaking, compatible, b.key)
        if a.key != b.key:
            breaking.append(f"child table {name}: key changed")
        if a.path != b.path:
            breaking.append(f"child table {name}: path changed")
        if a.description != b.description:
            compatible.append(f"child table {name}: description changed")


def _columns(names: list[str], show: int = 5) -> str:
    """"column a", or "7 columns (a, b, c, d, e and 2 more)"."""
    if len(names) == 1:
        return f"column {names[0]}"
    more = f" and {len(names) - show} more" if len(names) > show else ""
    return f"{len(names)} columns ({', '.join(names[:show])}{more})"


def _column_changes(old: list[Any], new: list[Any], where: str, breaking: list[str], compatible: list[str],
                    key: list[str]) -> None:
    old_cols = {c.name: c for c in old}
    new_cols = {c.name: c for c in new}
    for name in old_cols.keys() - new_cols.keys():
        breaking.append(f"{where}column {name} removed or renamed")
    for name in sorted(new_cols.keys() - old_cols.keys()):
        if new_cols[name].required:
            breaking.append(f"{where}new column {name} is required")
        else:
            compatible.append(f"{where}new optional column {name}")
    both = [c.name for c in new if c.name in old_cols]
    if out := [n for n in both if new_cols[n].staging_only and not old_cols[n].staging_only]:
        breaking.append(f"{where}{_columns(out)} no longer {'go' if len(out) > 1 else 'goes'} to the datalake")
    if back := [n for n in both if old_cols[n].staging_only and not new_cols[n].staging_only]:
        compatible.append(f"{where}{_columns(back)} now {'go' if len(back) > 1 else 'goes'} to the datalake")
    for name in sorted(old_cols.keys() & new_cols.keys()):
        a, b = old_cols[name], new_cols[name]
        if a.type != b.type:
            breaking.append(f"{where}column {name} type {a.type} -> {b.type}")
        elif a.time_zone_from != b.time_zone_from and b.type == "timestamp":
            now = f"the time zone in {b.time_zone_from}" if b.time_zone_from else "UTC"
            loaded = ("It is part of the key, so Reprocess adds rows already loaded a second time" if name in key else
                      "Rows already loaded keep the time they have, even after Reprocess")
            breaking.append(f"{where}column {name} is now read with {now}. {loaded}")
        if b.required and not a.required:
            breaking.append(f"{where}column {name} is now required")
        if (a.source, a.pick) != (b.source, b.pick):
            breaking.append(f"{where}column {name} source header changed")
        if (a.pattern, a.description, a.required) != (b.pattern, b.description, b.required) and not (
            b.required and not a.required
        ):
            compatible.append(f"{where}column {name} pattern, description or required flag changed")


def snake_case(header: str) -> str:
    name = re.sub(r"[^0-9a-zA-Z]+", "_", header).strip("_").lower()
    if not name or not name[0].isalpha():
        name = f"col_{name}" if name else "col"
    return name


def draft_from_schema_event(settings: Settings, spec: ObjectSpec, event: dict[str, Any]) -> dict[str, Any]:
    """The current spec with the event's new columns added as optional strings, for the editor."""
    data = spec.model_dump(mode="json")
    lists = {t["path"]: t for t in data.get("child_tables") or []}
    for header in event.get("added", []):
        table = data
        where, inside = json_path.split_item_path(header) if spec.has_lists else ("", header)
        if where:  # an attribute inside a list goes to the table of that list
            if where not in lists:
                continue  # that table is no longer in the spec
            table, header = lists[where], inside
        taken = {c["name"] for c in table["columns"]} | set(table["key"]) | (set(spec.key) if table is not data else set())
        name = onboard.snake_case(json_path.parse_path(header)[-1]) if spec.is_json or where else snake_case(header)
        while name in taken:
            name += "_new"
        table["columns"].append({
            "name": name, "source": header, "type": "string", "required": False,
            "pattern": None, "time_zone_from": None,
            "description": f"Added from the schema change in {event.get('file')}",
        })
    return data


# Rename (D45) -------------------------------------------------------------------------------------

def rename_check(settings: Settings, domain: str, obj: str) -> dict[str, Any]:
    """Whether the UI can rename this object, and why not when it cannot."""
    if obj in _object_paths(settings, domain) and (why := waiting_problem(settings, load_object(settings, domain, obj))):
        return {"allowed": False, "reason": why}
    if obj in baseline_paths(settings, domain):
        return {"allowed": False,
                "reason": "This object is defined by a spec file in the repo (specs/). Rename it there in a "
                          "pull request, so the file name, the spec and its history stay together."}
    group = _run_group_of(settings, domain, obj)
    if group:
        return {"allowed": False, "reason": f"This object is in run group {group}. Remove it from the group first."}
    return {"allowed": True, "reason": None}


def waiting_problem(settings: Settings, spec: ObjectSpec) -> str | None:
    """A new name moves the tables, and rows that wait in staging must be in the datalake before that (D212)."""
    from prism.core import waiting

    found = waiting.batches(settings, spec)
    return f"{waiting.note(sum(b['rows'] for b in found))} for {spec.object}. Load the waiting rows first." if found else None


def _run_group_of(settings: Settings, domain: str, obj: str) -> str | None:
    from prism.core import run_groups

    try:
        return run_groups.group_of(settings, domain, obj)
    except Exception:  # noqa: BLE001 - an unreadable group must not block the object page
        return None


def rename_object(settings: Settings, domain: str, old: str, new: str) -> dict[str, Any]:
    """Rename an object onboarded from the UI: its published versions, drafts, tables and run history.

    An object onboarded but not yet published has only a draft, so only the draft moves.
    """
    load_domain(settings, domain)
    new = (new or "").strip()
    if not _safe_name(new):
        raise lifecycle.LifecycleError("object name must be snake_case (lowercase letters, digits, underscores)")
    if new == old:
        raise lifecycle.LifecycleError("the new name is the same as the current one")
    paths = _object_paths(settings, domain)
    if new in paths or lifecycle.open_draft(settings, domain, new):
        raise lifecycle.LifecycleError(f"{domain}.{new} already exists; pick another name")
    exists = old in paths if _safe_name(old) else False
    if not exists and not (_safe_name(old) and lifecycle.open_draft(settings, domain, old)):
        raise NotFound(f"object {domain}.{old} not found")
    check = rename_check(settings, domain, old)
    if not check["allowed"]:
        raise lifecycle.LifecycleError(check["reason"])
    from prism.core import asset_locks, watermarks

    asset_locks.guard(settings, "object", domain, old, published=exists, action="rename")  # D171
    with _run_lock:
        tables: list[str] = []
        lists: list[str] = []
        if exists:
            spec = load_object(settings, domain, old)
            lists = [t.name for t in spec.child_tables]
            renamed = spec.model_copy(update={"object": new})
            _check_table_names(settings, domain, renamed, new)
            if renamed.table_name != spec.table_name:
                with engine_session(settings) as engine:
                    tables = engine.rename_tables(spec.table_name, renamed.table_name)
                    for a, b in zip(spec.child_specs(), renamed.child_specs()):
                        engine.rename_tables(a.table_name, b.table_name)
            ledger = Ledger(settings.warehouse)
            for a, b in zip(spec.child_specs(), renamed.child_specs()):
                ledger.rename_table(a.table_name, b.table_name)
            ledger.rename_object(old, new, spec.table_name, renamed.table_name)
            from prism.core.run_control import RunControl

            RunControl(settings.warehouse).rename_day_checks(domain, old, new, renamed.table_name)
            if spec.has_lists:
                from prism.core import json_source

                json_source.rename(settings, spec.table_name, renamed.table_name)
            watermarks.rename_table(settings, spec.table_name, renamed.table_name)
        lifecycle.rename_store(settings, domain, old, new)
        from prism.core import lumen_pins

        lumen_pins.rename(settings, domain, "objects", old, new)
        from prism.core import job_start

        job_start.rename(settings, domain, old, new)  # the start mode follows the object (D113)
        from prism.core import query

        query.rename_scope(settings, domain, "object", old, new)  # saved queries follow the object (D102)
        from prism.core import glossary

        glossary.rename_object(settings, domain, old, new, lists)  # what people wrote about its columns (D195)
    asset_locks.renamed(settings, "object", domain, old, new)
    return {"domain": domain, "old": old, "object": new, "tables_renamed": tables}


def delete_check(settings: Settings, domain: str, obj: str) -> dict[str, Any]:
    """Whether the UI can delete this object, and why not when it cannot (D72). A seeded object from specs/ is
    removed from this workspace only; Reset local data brings it back (D76)."""
    from prism.core import modelling

    users = modelling.models_using(settings, domain, obj)
    try:
        children = [c.object for c in load_object(settings, domain, obj).child_specs()]
    except NotFound:  # onboarded but not published yet
        children = []
    users = sorted({*users, *(m for c in children for m in modelling.models_using(settings, domain, c))})
    if users:
        return {"allowed": False, "reason": f"Models use this object: {', '.join(users)}. Remove it from them first."}
    group = _run_group_of(settings, domain, obj)
    if group:
        return {"allowed": False, "reason": f"This object is in run group {group}. Remove it from the group first."}
    return {"allowed": True, "reason": None, "seeded": obj in baseline_paths(settings, domain)}


def delete_object(settings: Settings, domain: str, obj: str) -> dict[str, Any]:
    """Delete an object and everything it left behind (D72): published versions and drafts,
    its tables on both engines (local and Spark), loaded-file records, runs, run control load state and the jdbc
    watermark. Landing files stay. Run history in the run control stays, under the never-reused object id."""
    load_domain(settings, domain)
    exists = _safe_name(obj) and obj in _object_paths(settings, domain)
    if not exists and not (_safe_name(obj) and lifecycle.open_draft(settings, domain, obj)):
        raise NotFound(f"object {domain}.{obj} not found")
    check = delete_check(settings, domain, obj)
    if not check["allowed"]:
        raise lifecycle.LifecycleError(check["reason"])
    from prism.core import asset_locks, jdbc_source

    asset_locks.guard(settings, "object", domain, obj, published=bool(exists), action="delete")  # D171
    from prism.core.run_control import RunControl, object_key

    dropped: dict[str, list[str]] = {"local": [], "spark": []}
    tables = [obj]
    with _run_lock:
        if exists:
            spec = load_object(settings, domain, obj)
            tables += [c.object for c in spec.child_specs()]
            names = [spec.table_name, *(c.table_name for c in spec.child_specs())]
            with engine_session(settings, "local") as engine:
                for name in names:
                    with suppress(Exception):  # only an object with a change list has one (D187)
                        engine.catalog.drop_table(f"datalake.{change_list.table_name(name)}")
                    for layer in LAYERS:
                        try:
                            engine.catalog.drop_table(f"{layer}.{name}")
                            dropped["local"].append(layer) if name == spec.table_name else None
                        except Exception:  # noqa: BLE001 - never created on this engine
                            pass
            try:
                from prism.engine.spark_iceberg import drop_spark_tables

                dropped["spark"] = drop_spark_tables(settings, spec.table_name)
                for name in names[1:]:
                    drop_spark_tables(settings, name)
            except ImportError:
                pass
            Ledger(settings.warehouse).forget_object(obj, spec.table_name)
            for s in (spec, *spec.child_specs()):
                RunControl(settings.warehouse).forget_object(object_key(s))
            RunControl(settings.warehouse).forget_day_checks(domain, obj)
            if spec.has_lists:
                from prism.core import json_source

                json_source.forget(settings, spec.table_name)
            jdbc_source.forget_watermark(settings, spec.table_name)
            from prism.core import rest_pull, salesforce_pubsub, salesforce_pull

            rest_pull.forget_watermark(settings, spec.table_name)
            salesforce_pull.forget_watermark(settings, spec.table_name)
            salesforce_pubsub.forget_replay(settings, spec.table_name)
        drafts = lifecycle.delete_store(settings, domain, obj)
        from prism.core import lumen_pins

        lumen_pins.forget(settings, domain, "objects", obj)
        from prism.core import job_start

        job_start.forget(settings, domain, obj)
        from prism.core import glossary

        glossary.forget(settings, domain, tables)  # a new object with this name starts clean (D195)
        seeded = obj in baseline_paths(settings, domain)
        if seeded:  # the repo file stays; this workspace stops loading it (D76)
            from prism.core import local_overrides

            local_overrides.hide_object(settings, domain, obj)
    asset_locks.done(settings, "object", domain, obj, "deleted")
    return {"domain": domain, "object": obj, "tables_dropped": dropped, "drafts_discarded": drafts,
            "seeded": seeded}


# Onboarding ---------------------------------------------------------------------------------------

def profile_sample(settings: Settings, sample_id: str, records_path: str | None = None,
                   kind: str | None = None, lists: dict[str, str] | None = None) -> dict[str, Any]:
    try:
        return onboard.profile_sample(settings, sample_id, records_path, kind, lists)
    except LookupError as exc:
        raise NotFound(str(exc)) from exc


def onboard_suggestions(settings: Settings, domain: str, sample_id: str, system: str) -> dict[str, Any]:
    try:
        sample = onboard.get_sample(settings, sample_id)
    except LookupError as exc:
        raise NotFound(str(exc)) from exc
    return {"object": onboard.suggest_object_name(system, sample["name"]),
            "file_pattern": onboard.suggest_file_pattern(sample["name"]),
            "loaded_before": sample_loaded_before(settings, sample.get("sha256") or "")}


def sample_loaded_before(settings: Settings, file_hash: str) -> list[dict[str, Any]]:
    """Objects that already loaded a file with the sample's content (D130): onboarding says so, since a second
    object over the same file is usually a mistake. Matched by content hash, the key of the loaded-file ledger."""
    if not file_hash:
        return []
    hits = Ledger(settings.warehouse).loaded_by_hash(file_hash)
    if not hits:
        return []
    by_table: dict[str, tuple[str, str]] = {}
    for name in domain_store.domain_files(settings):
        for spec in live_specs(settings, name):
            by_table[spec.table_name] = (spec.domain, spec.object)
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    for h in hits:
        dom, obj = by_table.get(h["table"], (None, None))
        if obj is None:  # the object was deleted or renamed since; its ledger entry no longer names a live object
            continue
        seen.setdefault((dom, obj), {"domain": dom, "object": obj, "batch_id": h.get("batch_id"),
                                     "file": h.get("file"), "time": h.get("time")})
    return list(seen.values())


def ai_status(settings: Settings) -> dict[str, Any]:
    """Whether AI drafting can be attempted with the configured provider (D29)."""
    from prism.core import llm

    return llm.status(llm.load_llm_settings(settings))


def onboard_draft(settings: Settings, domain: str, system: str, obj: str, sample_id: str,
                  use_ai: bool = False, records_path: str | None = None, kind: str | None = None,
                  lists: dict[str, str] | None = None) -> dict[str, Any]:
    """Start a draft for a new object from a profiled sample: rule-based, or AI with a rule-based fallback. A JSON
    sample is always drafted by rules; records_path, kind and lists are the person's choices for it (D178)."""
    dom = load_domain(settings, domain)
    systems = {s.name: s for s in dom.source_systems}
    if system not in systems:
        raise lifecycle.LifecycleError(f"{system!r} is not a source system of {domain}")
    try:
        is_json = onboard.is_json_sample(onboard.get_sample(settings, sample_id)["name"])
    except LookupError as exc:
        raise NotFound(str(exc)) from exc
    method = systems[system].method("file_json" if is_json else "file_csv")
    if not method:  # the method is added first (D104)
        raise lifecycle.LifecycleError(f"{system!r} has no {'JSON files' if is_json else 'File based'} method; add it "
                                       "to the system, then onboard from a sample file")
    if not _safe_name(obj):
        raise lifecycle.LifecycleError("object name must be snake_case (lowercase letters, digits, underscores)")
    if obj in _object_paths(settings, domain):
        raise lifecycle.LifecycleError(f"{domain}.{obj} already exists; edit its spec instead")
    existing = lifecycle.open_draft(settings, domain, obj)
    if existing:
        return existing
    _check_table_names(settings, domain, None, obj)
    profile = profile_sample(settings, sample_id, records_path, kind, lists)
    if is_json:
        return _json_draft(settings, profile, domain, system, obj, dom.owner, method.landing_location, sample_id)
    data = onboard.draft_from_profile(profile, domain=domain, system=system, obj=obj, owner=dom.owner,
                                      landing=method.landing_location)
    extra: dict[str, Any] = {"sample_id": sample_id, "drafter": "rules", "ai": None}
    from prism.core import ai_draft, sensitive_data

    # Sensitivity labels are proposed from header names and the profiled values, with or without AI (D154).
    rows = ai_draft.read_sample_rows(onboard.get_sample(settings, sample_id)["path"], onboard.PROFILE_ROWS)
    guard = sensitive_data.Guard.for_settings(settings)
    data = ai_draft.label_columns(data, guard, rows)
    if use_ai:
        from prism.core import llm

        result = ai_draft.draft_with_ai(llm.load_llm_settings(settings), profile,
                                        rows[:ai_draft.SAMPLE_ROWS], data, check_rows=rows, guard=guard)
        data = result.pop("spec")
        extra["drafter"] = result["drafter"]
        extra["ai"] = result
    return lifecycle.create_draft(settings, domain, obj, data, None, source="onboard", extra=extra)


def json_lists(settings: Settings, draft_id: str, records_path: str | None = None, kind: str | None = None
               ) -> dict[str, Any]:
    """Every list in the object's data, each with the table it would give, for the spec editor (D178). Reads the
    newest landed file, else the sample the draft was made from."""
    from prism.core import json_onboard

    try:
        draft = lifecycle.get_draft(settings, draft_id)
    except LookupError as exc:
        raise NotFound(str(exc)) from exc
    if (draft["spec"].get("source") or {}).get("connector") == "rest_api":
        from prism.core import rest_source

        return rest_source.draft_lists(settings, draft)
    path = None
    try:
        landed = landed_files(settings, ObjectSpec.model_validate(draft["spec"]))
        path = landed[-1] if landed else None
    except ValidationError:
        pass  # a draft with a mistake in it can still use its sample
    try:
        path = path or Path(onboard.get_sample(settings, draft.get("sample_id") or "")["path"])
        found = json_onboard.profile(path, records_path=records_path, kind=kind,
                                     lists={json_onboard.ANY_LIST: json_onboard.TABLE})
    except LookupError as exc:
        raise lifecycle.LifecycleError("There is no landed file and no sample to read. Load a file first") from exc
    except json_onboard.JsonSampleError as exc:
        raise lifecycle.LifecycleError(str(exc)) from exc
    tables = {t["path"]: t for t in json_onboard.child_table_specs(found)}
    return {"file": path.name, "lists": [{**one, "table": tables[one["path"]]} for one in found["lists"]
                                         if one["path"] in tables]}


def _json_draft(settings: Settings, profile: dict[str, Any], domain: str, system: str, obj: str, owner: str,
                landing: str | None, sample_id: str) -> dict[str, Any]:
    from prism.core import json_onboard, json_source, sensitive_data

    data = json_onboard.draft(profile, domain=domain, system=system, obj=obj, owner=owner, landing=landing)
    guard = sensitive_data.Guard.for_settings(settings)
    for table, found in ((data, profile), *zip(data["child_tables"],
                                               [t for t in profile["child_tables"] if t["columns"]])):
        json_onboard.label_columns(table["columns"], found["columns"], guard)
    try:
        json_source.learn(settings, ObjectSpec.model_validate(data), profile["attributes"])
    except ValidationError:
        pass  # the editor shows what to correct; the first load then only learns
    return lifecycle.create_draft(settings, domain, obj, data, None, source="onboard",
                                  extra={"sample_id": sample_id, "drafter": "rules", "ai": None})
