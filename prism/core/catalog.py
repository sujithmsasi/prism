"""Read and run domains and objects for front ends (FastAPI now, the MCP server later).

Everything the UI shows comes from here: domain and object specs on disk, runs, test results and
schema events from the ledger (D20), and table previews from the engine.
"""

from __future__ import annotations

import gc
import re
import shutil
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator

from pydantic import ValidationError

from prism.core.config import Settings
from prism.core.ledger import Ledger
from prism.core.spec import DomainSpec, ObjectSpec
from prism.core.spec_io import dump_object_spec, load_domain_spec, load_object_spec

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


def make_engine(settings: Settings):
    from prism.engine.local_iceberg import LocalIcebergEngine

    return LocalIcebergEngine(settings)


@contextmanager
def engine_session(settings: Settings) -> Iterator[Any]:
    with _run_lock:
        engine = make_engine(settings)
        try:
            yield engine
        finally:
            close = getattr(engine, "close", None)
            if close:
                close()


# Specs on disk -----------------------------------------------------------------------------------

def list_domains(settings: Settings) -> list[dict[str, Any]]:
    out = []
    if not settings.specs.exists():
        return out
    for path in sorted(settings.specs.glob(f"*/{DOMAIN_FILE}")):
        spec = load_domain_spec(path)
        objects = list(_object_paths(settings, spec.domain))
        out.append({**spec.model_dump(mode="json"), "object_count": len(objects), "objects": objects})
    return out


def load_domain(settings: Settings, domain: str) -> DomainSpec:
    path = settings.specs / domain / DOMAIN_FILE
    if not _safe_name(domain) or not path.exists():
        raise NotFound(f"domain {domain!r} not found")
    return load_domain_spec(path)


def _safe_name(value: str) -> bool:
    return bool(re.fullmatch(r"[a-z][a-z0-9_]*", value))


def _object_paths(settings: Settings, domain: str) -> dict[str, Path]:
    folder = settings.specs / domain
    return {p.stem: p for p in sorted(folder.glob("*.yaml")) if not p.name.startswith("_")}


def load_object(settings: Settings, domain: str, obj: str) -> ObjectSpec:
    load_domain(settings, domain)
    path = _object_paths(settings, domain).get(obj) if _safe_name(obj) else None
    if path is None:
        raise NotFound(f"object {domain}.{obj} not found")
    return load_object_spec(path)


def object_yaml(settings: Settings, domain: str, obj: str) -> str:
    load_object(settings, domain, obj)
    return _object_paths(settings, domain)[obj].read_text(encoding="utf-8")


# Runs, tests and schema events -------------------------------------------------------------------

def runs_for(settings: Settings, spec: ObjectSpec) -> list[dict[str, Any]]:
    """Runs of one object, newest first."""
    runs = [r for r in Ledger(settings.warehouse).runs() if r.get("table") == spec.table_name]
    return sorted(runs, key=lambda r: r.get("started", ""), reverse=True)


def schema_events_for(settings: Settings, spec: ObjectSpec) -> list[dict[str, Any]]:
    events = [e for e in Ledger(settings.warehouse).schema_events() if e.get("object") == spec.object]
    return sorted(events, key=lambda e: e.get("time", ""), reverse=True)


def test_summary(run: dict[str, Any] | None) -> dict[str, int]:
    checks = (run or {}).get("checks", [])
    statuses = [c.get("status") for c in checks]
    return {
        "total": len(checks),
        "passed": statuses.count("pass"),
        "failed": statuses.count("FAIL"),
        "warned": statuses.count("warn"),
    }


def object_summary(settings: Settings, spec: ObjectSpec, engine=None) -> dict[str, Any]:
    runs = runs_for(settings, spec)
    last = runs[0] if runs else None
    last_tested = next((r for r in runs if r.get("checks")), None)
    events = schema_events_for(settings, spec)
    if engine is None:
        with engine_session(settings) as owned:
            base_rows = owned.count(spec, "base")
    else:
        base_rows = engine.count(spec, "base")
    return {
        "domain": spec.domain,
        "object": spec.object,
        "description": spec.description,
        "owner": spec.owner,
        "system": spec.source.system,
        "connector": spec.source.connector,
        "freshness_tier": spec.freshness_tier,
        "load_mode": spec.load_mode,
        "history": spec.base.history,
        "table_name": spec.table_name,
        "column_count": len(spec.columns),
        "key": spec.key,
        "spec_version": spec.spec_version,
        "last_run": _run_brief(last),
        "tests": test_summary(last_tested),
        "open_alerts": sum(1 for e in events if e.get("decision") == "pending"),
        "base_rows": base_rows,
    }


def _run_brief(run: dict[str, Any] | None) -> dict[str, Any] | None:
    if not run:
        return None
    return {k: run.get(k) for k in ("batch_id", "file", "status", "message", "started", "finished", "rows")}


def domain_overview(settings: Settings, domain: str) -> dict[str, Any]:
    spec = load_domain(settings, domain)
    with engine_session(settings) as engine:
        objects = [object_summary(settings, load_object_spec(p), engine)
                   for p in _object_paths(settings, domain).values()]
    return {**spec.model_dump(mode="json"), "objects": objects}


def object_detail(settings: Settings, domain: str, obj: str) -> dict[str, Any]:
    spec = load_object(settings, domain, obj)
    return {
        "summary": object_summary(settings, spec),
        "spec": spec.model_dump(mode="json"),
        "yaml": object_yaml(settings, domain, obj),
    }


# Data preview ------------------------------------------------------------------------------------

def _json_value(value: Any) -> Any:
    """Keep amounts exact (Decimal as text) and timestamps as ISO strings."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def preview(settings: Settings, spec: ObjectSpec, layer: str, limit: int = PREVIEW_LIMIT) -> dict[str, Any]:
    if layer not in LAYERS:
        raise NotFound(f"layer {layer!r} not found; use one of {list(LAYERS)}")
    limit = max(1, min(limit, PREVIEW_LIMIT))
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


# Running -----------------------------------------------------------------------------------------

def landed_files(settings: Settings, spec: ObjectSpec) -> list[Path]:
    location = Path(spec.source.location)
    if location.parts and location.parts[0] == "landing":
        location = Path(*location.parts[1:])
    return sorted((settings.landing / location).rglob(spec.source.file_pattern))


def run_object(settings: Settings, spec: ObjectSpec, *, sample: str | None = None,
               force: bool = False) -> list[dict[str, Any]]:
    """Run now. With a sample, land that synthetic file first and run it; otherwise run every landed file.

    Files already loaded are skipped by the pipeline unless force is set.
    """
    from prism.connectors.file_csv import land_file
    from prism.core.pipeline import run_file

    with _run_lock:
        if sample is not None:
            files = [land_file(settings, spec, sample_file(settings, sample))]
        else:
            files = landed_files(settings, spec)
        with engine_session(settings) as engine:
            return [run_file(settings, spec, f, engine, force=force).to_dict() for f in files]


def sample_file(settings: Settings, name: str) -> Path:
    if name not in SAMPLES:
        raise NotFound(f"sample {name!r} not found; use one of {list(SAMPLES)}")
    from data.synthetic.generate import write_fixtures

    return write_fixtures(settings.root / "data" / "synthetic" / "out")[name]


def reset_local_data(settings: Settings) -> None:
    """Delete landing and warehouse, only when both are inside the repo folder."""
    for path in (settings.landing, settings.warehouse):
        resolved = path.resolve()
        if settings.root.resolve() not in resolved.parents:
            raise PermissionError(f"refusing to delete {resolved}: it is outside the repo; reset it by hand")
    with _run_lock:
        gc.collect()  # drop any catalog connections still open, so Windows can delete catalog.db
        for path in (settings.landing, settings.warehouse):
            if path.exists():
                shutil.rmtree(path.resolve())


# Spec editor preview -----------------------------------------------------------------------------

def preview_spec(data: dict[str, Any], published: ObjectSpec | None = None) -> dict[str, Any]:
    """Validate an edited spec and return the canonical YAML, or errors with field paths.

    With the published spec, also label the change as none, compatible or breaking (D16).
    """
    try:
        spec = ObjectSpec.model_validate(data)
    except ValidationError as exc:
        errors = [{"loc": [str(p) for p in e["loc"]], "msg": e["msg"].removeprefix("Value error, ")}
                  for e in exc.errors()]
        return {"valid": False, "errors": errors, "yaml": None, "change": None}
    change = classify_change(published, spec) if published is not None else None
    return {"valid": True, "errors": [], "yaml": dump_object_spec(spec), "change": change}


def classify_change(old: ObjectSpec, new: ObjectSpec) -> dict[str, Any]:
    """Compatible: new optional column, tests, descriptions, owner. Breaking: anything that changes data in base."""
    breaking: list[str] = []
    compatible: list[str] = []
    old_cols = {c.name: c for c in old.columns}
    new_cols = {c.name: c for c in new.columns}
    for name in old_cols.keys() - new_cols.keys():
        breaking.append(f"column {name} removed or renamed")
    for name in sorted(new_cols.keys() - old_cols.keys()):
        if new_cols[name].required:
            breaking.append(f"new column {name} is required")
        else:
            compatible.append(f"new optional column {name}")
    for name in sorted(old_cols.keys() & new_cols.keys()):
        a, b = old_cols[name], new_cols[name]
        if a.type != b.type:
            breaking.append(f"column {name} type {a.type} -> {b.type}")
        if b.required and not a.required:
            breaking.append(f"column {name} is now required")
        if a.source != b.source:
            breaking.append(f"column {name} source header changed")
        if (a.pattern, a.description, a.required) != (b.pattern, b.description, b.required) and not (
            b.required and not a.required
        ):
            compatible.append(f"column {name} pattern, description or required flag changed")
    if old.key != new.key:
        breaking.append("key changed")
    if old.base.history != new.base.history:
        breaking.append(f"history {old.base.history} -> {new.base.history}")
    if old.tests != new.tests:
        compatible.append("tests changed")
    rest = {"columns", "key", "base", "tests"}
    if old.model_dump(exclude=rest) != new.model_dump(exclude=rest) or old.base.dedupe != new.base.dedupe \
            or old.base.description != new.base.description:
        compatible.append("basics, source or base settings changed")
    kind = "breaking" if breaking else "compatible" if compatible else "none"
    return {"kind": kind, "breaking": breaking, "compatible": compatible}


def snake_case(header: str) -> str:
    name = re.sub(r"[^0-9a-zA-Z]+", "_", header).strip("_").lower()
    if not name or not name[0].isalpha():
        name = f"col_{name}" if name else "col"
    return name


def draft_from_schema_event(settings: Settings, spec: ObjectSpec, event: dict[str, Any]) -> dict[str, Any]:
    """The current spec with the event's new columns added as optional strings, for the editor."""
    data = spec.model_dump(mode="json")
    taken = {c["name"] for c in data["columns"]}
    for header in event.get("added", []):
        name = snake_case(header)
        while name in taken:
            name += "_new"
        taken.add(name)
        data["columns"].append({
            "name": name, "source": header, "type": "string", "required": False,
            "pattern": None, "time_zone_from": None,
            "description": f"Added from the schema change in {event.get('file')}",
        })
    return data

