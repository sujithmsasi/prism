"""Design, preview and run base and master models locally (D50, D51).

Model specs live in the repo under specs/<domain>/models/ (examples) and in the local store
warehouse/_prism/models/<domain>/<model>/ (draft.yaml, published.yaml, runs.jsonl), like source specs (D27).

The local model engine is DuckDB in memory over Arrow tables. Each input is the current state of a catalog
object (its datalake rows, latest row per key) or, when the object has no data yet, a seeded synthetic sample
made from its spec. Preview writes nothing; a run rebuilds the Iceberg table <layer>.<model> in full.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack, contextmanager, nullcontext
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import yaml
from pydantic import ValidationError

from prism.core import activity, asset_locks, catalog, lifecycle, local_overrides
from prism.core.config import Settings
from prism.core import (change_list, changed_rows, code_lists, grounding, input_rename, live_job, live_model, model_history, model_steps, sql_reach, sql_view,
                        surrogate_keys, table_format, waiting)
from prism.core.ledger import Ledger
from prism.core.model_spec import (
    FULL_EVERY,
    Build,
    Mapping,
    ModelInput,
    ModelSpec,
    OutputColumn,
    compile_mapping,
    mapping_problem,
    format_sql,
    model_sql,
    reads_live,
)
from prism.core.row_hash import MODEL_COLUMNS, key_hash, record_hash, repeated_keys
from prism.core.run_log import log
from prism.core.sample_data import arrow_type, sample_table
from prism.core.spec import ObjectSpec
from prism.core.spec_io import safe_load

PREVIEW_ROWS = 50
FAIL_SAMPLES = 5
MAX_DEPTH = 5
MODELS_DIR = "models"
AUDIT_COLUMNS = {"created_at", "updated_at"}  # source-system audit columns; kept from the primary input only
SAMPLE_LOADED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)  # load time of every synthetic sample row (D128)


class ModelError(ValueError):
    """A model that cannot be built: bad SQL, an unknown input, a key column missing from the output."""


# Store -------------------------------------------------------------------------------------------

def _baseline_dir(settings: Settings, domain: str) -> Path:
    return settings.specs / domain / MODELS_DIR


def _local_dir(settings: Settings, domain: str, model: str | None = None) -> Path:
    base = settings.warehouse / "_prism" / "models" / domain
    return base / model if model else base


class _Dumper(yaml.SafeDumper):
    pass


def _str(dumper: yaml.SafeDumper, data: str) -> yaml.Node:
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|" if "\n" in data else None)


_Dumper.add_representer(str, _str)


_STEP_DEFAULTS = {"checkpoint": False, "compute": "spark"}


def _tidy(data: dict[str, Any]) -> dict[str, Any]:
    """Leave defaults of the newer fields out of the YAML, so older specs read as before and steps stay short."""
    for inp in data.get("inputs", []):
        if inp.get("read") == "current":
            inp.pop("read")
    build = data.get("build", {})
    if build.get("mode") != "steps":
        build.pop("steps", None)
        build.pop("output", None)
    steps = []
    for st in build.get("steps", []):
        st = {k: v for k, v in st.items() if _STEP_DEFAULTS.get(k, object()) != v and v != []}
        head = {k: st.pop(k) for k in ("name", "type") if k in st}
        steps.append({**head, **st})
    if "steps" in build:
        build["steps"] = steps
    for key in ("params",):
        if not data.get(key):
            data.pop(key, None)
    return data


def dump_model(spec: ModelSpec) -> str:
    data = _tidy(spec.model_dump(mode="json", exclude_none=True))
    if not (data.get("agent") or {}).get("skill") and not (data.get("agent") or {}).get("requirements"):
        data.pop("agent", None)
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=120)


def _read(path: Path) -> ModelSpec:
    return ModelSpec.model_validate(safe_load(path.read_text(encoding="utf-8")))


def _published(p: dict[str, Path]) -> bool:
    return p["published"].exists() or p["baseline"].exists()


def _guard(settings: Settings, domain: str, model: str, action: str, layer: str | None = None) -> None:
    """Only the person who holds the model's lock changes it (D171)."""
    asset_locks.guard(settings, "model", domain, model, published=_published(_paths(settings, domain, model)),
                      action=action, layer=layer)


def _paths(settings: Settings, domain: str, model: str) -> dict[str, Path]:
    local = _local_dir(settings, domain, model)
    return {"draft": local / "draft.yaml", "published": local / "published.yaml",
            "baseline": _baseline_dir(settings, domain) / f"{model}.yaml", "runs": local / "runs.jsonl",
            "versions": local / "versions.jsonl", "specs": local / "versions",
            "check": local / "changed-check.json", "earlier": local / "earlier.yaml"}


def model_names(settings: Settings, domain: str) -> list[str]:
    hidden = set(local_overrides.load(settings, domain)["hidden_models"])
    names = {p.stem for p in _baseline_dir(settings, domain).glob("*.yaml") if p.stem not in hidden}
    local = _local_dir(settings, domain)
    if local.exists():
        names |= {p.name for p in local.iterdir() if (p / "draft.yaml").exists() or (p / "published.yaml").exists()}
    return sorted(n for n in names if catalog._safe_name(n))


def load_model(settings: Settings, domain: str, model: str, *, prefer_draft: bool = True) -> tuple[ModelSpec, str]:
    """The model spec and its status: draft (unpublished changes), published (from the UI) or baseline (repo)."""
    if not catalog._safe_name(model):
        raise catalog.NotFound(f"model {domain}.{model} not found")
    p = _paths(settings, domain, model)
    order = (["draft"] if prefer_draft else []) + ["published", "baseline"]
    hidden = model in local_overrides.load(settings, domain)["hidden_models"]
    for status in order:
        if status == "baseline" and hidden:
            continue
        if p[status].exists():
            return _read(p[status]), status
    raise catalog.NotFound(f"model {domain}.{model} not found")


def layer_counts(settings: Settings, domain: str) -> dict[str, int]:
    """Models per layer for the side bar (D132). Reads only each spec's layer, so every page can afford it."""
    counts = {"base": 0, "master": 0, "mart": 0}
    hidden = set(local_overrides.load(settings, domain)["hidden_models"])
    for name in model_names(settings, domain):
        p = _paths(settings, domain, name)
        path = next((p[s] for s in ("draft", "published", "baseline")
                     if p[s].exists() and not (s == "baseline" and name in hidden)), None)
        if path is None:
            continue
        try:
            layer = (safe_load(path.read_text(encoding="utf-8")) or {}).get("layer", "base")
        except Exception:  # noqa: BLE001 - an unreadable model is left out of the counts, as from the list
            continue
        if layer in counts:
            counts[layer] += 1
    return {**counts, "total": sum(counts.values())}


def _runs(settings: Settings, domain: str, model: str) -> list[dict[str, Any]]:
    path = _paths(settings, domain, model)["runs"]
    if not path.exists():
        return []
    runs = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return sorted(runs, key=lambda r: r["started"], reverse=True)


def table_runs(settings: Settings, domain: str, model: str) -> list[dict[str, Any]]:
    """The runs, without a fill of the past that changed nothing: it says nothing about the rows of the table (D217)."""
    return [r for r in _runs(settings, domain, model) if not r.get("filled") or r["status"] == "passed"]


def models_using(settings: Settings, domain: str, obj: str) -> list[str]:
    """Models (draft, published or baseline) that read this object."""
    out = []
    for name in model_names(settings, domain):
        try:
            spec, _ = load_model(settings, domain, name)
        except Exception:  # noqa: BLE001 - an unreadable model uses nothing we can tell
            continue
        if any(i.kind == "object" and i.ref == obj for i in spec.inputs):
            out.append(name)
    return out


def models_by_input(settings: Settings, domain: str) -> dict[str, list[str]]:
    """Object -> the models (draft, published or baseline) that read it, reading each model once."""
    out: dict[str, list[str]] = {}
    for name in model_names(settings, domain):
        try:
            spec, _ = load_model(settings, domain, name)
        except Exception:  # noqa: BLE001 - an unreadable model uses nothing we can tell
            continue
        for ref in dict.fromkeys(i.ref for i in spec.inputs if i.kind == "object"):
            out.setdefault(ref, []).append(name)
    return out


def list_models(settings: Settings, domain: str) -> list[dict[str, Any]]:
    catalog.load_domain(settings, domain)
    out = []
    for name in model_names(settings, domain):
        try:
            spec, status = load_model(settings, domain, name)
        except Exception as exc:  # noqa: BLE001 - one unreadable model must not fail the page (D72)
            logging.getLogger("prism").warning("model %s.%s skipped: %s", domain, name, exc)
            continue
        runs = table_runs(settings, domain, name)
        out.append({"model": name, "layer": spec.layer, "description": spec.description, "status": status,
                    "inputs": [i.ref for i in spec.inputs], "mode": spec.build.mode, "key": spec.key,
                    "last_run": runs[0] if runs else None})
    return out


def model_detail(settings: Settings, domain: str, model: str) -> dict[str, Any]:
    spec, status = load_model(settings, domain, model)
    columns, build_error = [c.model_dump() for c in spec.columns], None
    if not columns:  # older specs and repo examples: work the target columns out from the build
        try:
            columns = [c.model_dump() for c in target_columns(settings, spec)]
        except (ModelError, catalog.NotFound) as exc:
            build_error = str(exc)
    from prism.core import change_requests  # it imports this module

    p = _paths(settings, domain, model)
    return {"spec": spec.model_dump(mode="json"), "status": status, "yaml": dump_model(spec),
            "publish_blocked": change_requests.publish_refusal(settings, domain, model),
            "sql": _display_sql(planned_sql(settings, spec)), "runs": _runs(settings, domain, model),
            "target_columns": columns, "build_error": build_error,
            "has_published": p["published"].exists() or p["baseline"].exists(), "earlier": _earlier(p),
            **({"live": live_model.about(settings, spec, _runs(settings, domain, model))} if reads_live(spec) else {}),
            **({"changed_check": changed_check_state(settings, spec)} if spec.load and spec.load.rebuild == "changed" else {})}


SPEC_TYPES = {"string": "string", "large_string": "string", "int32": "int", "int16": "int", "int8": "int",
              "int64": "bigint", "bool": "boolean", "date32[day]": "date", "double": "double", "float": "double"}


def spec_type(t: pa.DataType) -> str:
    """The spec type name for an output column (decimal(p,s), timestamp, ...)."""
    if pa.types.is_decimal(t):
        return f"decimal({t.precision},{t.scale})"
    if pa.types.is_timestamp(t):
        return "timestamp"
    return SPEC_TYPES.get(str(t), str(t))


def _describe(settings: Settings, spec: ModelSpec, names: list[str]) -> dict[str, str | None]:
    """Descriptions for output columns: the mapping's own, else the input column of the same name."""
    out: dict[str, str | None] = {}
    if spec.build.mode == "mapping" and spec.build.mapping:
        out.update({c.name: c.description for c in spec.build.mapping.columns if c.description})
    for inp in spec.inputs:
        try:
            cols, _ = _columns_of(settings, spec.domain, inp)
        except (ModelError, catalog.NotFound):
            continue
        for c in cols:
            if c["name"] in names and c.get("description") and not out.get(c["name"]):
                out[c["name"]] = c["description"]
    return out


def target_columns(settings: Settings, spec: ModelSpec, output: pa.Table | None = None) -> list[OutputColumn]:
    """Build the model (unless the output is given) and describe its columns."""
    if output is None:
        with catalog.engine_session(settings) as engine:
            output = _build(settings, engine, spec)["output"]
    desc = _describe(settings, spec, output.schema.names)
    return [OutputColumn(name=f.name, type=spec_type(f.type), description=desc.get(f.name)) for f in output.schema]


def validation_errors(exc: ValidationError) -> list[dict[str, str]]:
    return [{"path": ".".join(str(p) for p in e["loc"]) or "spec", "message": e["msg"].removeprefix("Value error, ")}
            for e in exc.errors()]


EXAMPLE_MARKS = ("written_by", "read_by")


def _example_rows(ex: dict[str, Any]) -> str:
    return json.dumps({k: ex.get(k) for k in ("inputs", "expect", "match")}, sort_keys=True, default=str)


def _earlier(p: dict[str, Path]) -> dict[str, Any] | None:
    """The model as it was before its SQL or mapping was replaced (D197)."""
    try:
        return _read(p["earlier"]).model_dump(mode="json") if p["earlier"].exists() else None
    except (ValidationError, ValueError, yaml.YAMLError):  # a copy that cannot be read must not close the model
        return None


def save_model_from_client(settings: Settings, domain: str, data: dict[str, Any],
                           earlier: dict[str, Any] | None = None, keep_versions: bool = False) -> dict[str, Any]:
    """A save from the Models page or any other client (D162). Who wrote and who read a worked example is set only
    by core: an example with the same name and rows as in the stored model keeps its marks, any other example
    loses them (it then counts as not recorded until a person reads it on a request).

    `earlier` is the model before a suggestion, the agent or a switch replaced how it is built. It is kept beside
    the draft, so the person can bring it back after a reload too (D197)."""
    stored: dict[str, dict[str, Any]] = {}
    try:
        spec, _ = load_model(settings, domain, str(data.get("model") or ""))
        stored = {e.name: e.model_dump(exclude_none=True) for e in spec.tests.examples}
    except Exception:  # noqa: BLE001 - a new model (or a copy) has nothing stored to keep
        pass
    tests = dict(data.get("tests") or {})
    examples = []
    for ex in tests.get("examples") or []:
        if not isinstance(ex, dict):
            examples.append(ex)
            continue
        clean = {k: v for k, v in ex.items() if k not in EXAMPLE_MARKS}
        before = stored.get(str(ex.get("name")))
        if before and _example_rows(before) == _example_rows(clean):
            clean.update({k: before[k] for k in EXAMPLE_MARKS if before.get(k)})
        examples.append(clean)
    if examples:
        data = {**data, "tests": {**tests, "examples": examples}}
    saved = save_model(settings, domain, data, keep_versions=keep_versions)
    if earlier:
        try:
            # SQL can be replaced before it has a key, and must be kept all the same.
            kept = ModelSpec.model_validate({**earlier, "domain": domain, "model": saved["spec"]["model"],
                                             "key": earlier.get("key") or saved["spec"]["key"]})
        except ValidationError:  # it was half typed: the open page still has it, and says so
            return saved
        saved["earlier"] = keep_earlier(settings, domain, kept)
    return saved


def keep_earlier(settings: Settings, domain: str, before: ModelSpec) -> dict[str, Any] | None:
    """Keep the model that a new build replaces, so a person can bring it back (D197, D207)."""
    p = _paths(settings, domain, before.model)
    p["earlier"].parent.mkdir(parents=True, exist_ok=True)
    p["earlier"].write_text(dump_model(before), encoding="utf-8")
    return _earlier(p)


def save_model(settings: Settings, domain: str, data: dict[str, Any], keep_versions: bool = False) -> dict[str, Any]:
    """Validate and save as the draft, with its target columns worked out from the build.

    A draft that does not build yet is still saved (without target columns); the detail says why.
    Returns the detail, or raises ValidationError or ModelError. `keep_versions`: the person has seen who reads the table
    that starts to keep its old versions (D214).
    """
    catalog.load_domain(settings, domain)
    spec = ModelSpec.model_validate({**data, "domain": domain})
    known = {*catalog._object_paths(settings, domain), *(t.object for t in catalog.live_tables(settings, domain))}
    for inp in spec.inputs:
        if inp.kind == "object" and inp.ref not in known:
            raise ModelError(f"input {inp.ref!r} is not an object in {domain}")
        if inp.kind == "model" and inp.ref not in model_names(settings, domain):
            raise ModelError(f"input {inp.ref!r} is not a model in {domain}")
        if inp.kind == "model" and inp.read == "history" and not load_model(settings, domain, inp.ref)[0].keeps_history:
            raise ModelError(f"{inp.ref} keeps no history, so it has no old versions to read. Read its latest rows, or turn on "
                             "Keep history in that model")
    _check_change_list_names(settings, domain, spec)
    _check_history_change(settings, spec, keep_versions)
    _check_key_change(settings, spec)
    live_model.expanded(settings, spec)  # refused here, with the reason: an input it cannot read live, or a link to a model without a key
    _guard(settings, domain, spec.model, "save", spec.layer)  # after the checks: a refused save locks nothing
    try:
        spec = spec.model_copy(update={"columns": target_columns(settings, spec)})
    except (ModelError, catalog.NotFound):
        spec = spec.model_copy(update={"columns": []})
    path = _paths(settings, domain, spec.model)["draft"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_model(spec), encoding="utf-8")
    return model_detail(settings, domain, spec.model)


def _check_key_change(settings: Settings, spec: ModelSpec) -> None:
    """A model that others link to keeps its surrogate key (D216)."""
    if spec.surrogate_key or spec.model not in model_names(settings, spec.domain):
        return
    linked = set()
    for name in model_names(settings, spec.domain):
        for draft in (True, False):
            try:
                other = load_model(settings, spec.domain, name, prefer_draft=draft)[0]
            except (catalog.NotFound, ModelError, ValidationError):
                continue
            linked |= {name} if any(k.model == spec.model for k in other.links) else set()
    if linked:
        raise ModelError(f"{', '.join(sorted(linked))} {'links' if len(linked) == 1 else 'link'} to the surrogate key of {spec.model}. Remove "
                         "the link there first")


def _check_history_change(settings: Settings, spec: ModelSpec, confirmed: bool) -> None:
    """Before a save turns history on or off for a table that has rows (D214)."""
    try:
        before, _ = load_model(settings, spec.domain, spec.model)
    except (catalog.NotFound, ModelError, ValidationError):
        return
    if before.keeps_history == spec.keeps_history or (confirmed and spec.keeps_history):
        return
    about = history_of(settings, before)
    table = f"{before.layer}.{before.model}"
    if about["keeps"] and not spec.keeps_history:
        raise ModelError(f"{table} keeps history, with {about['old']} old {'version' if about['old'] == 1 else 'versions'} now. "
                         "Turning it off, or another type or layer without history, is refused, because the old versions "
                         "would be lost. Make a new model instead")
    if spec.keeps_history and about["rows"] and not about["keeps"]:
        readers = f" In PRISM it is read by {', '.join(about['readers'])}: they get only the latest rows, as before." \
            if about["readers"] else ""
        raise ModelError(f"{table} has {about['rows']} {'row' if about['rows'] == 1 else 'rows'} now. It will also hold old "
                         f"versions.{readers} Saved queries, and reports outside PRISM, will see the old versions too. They must read only "
                         f"the rows with {settings.scd2('is_current')} = '{settings.scd2_flags['current']}'. Confirm this to save")


def history_of(settings: Settings, spec: ModelSpec) -> dict[str, Any]:
    """The table of a model now: who reads it, its latest rows and old versions, and whether it keeps versions. A table can be
    on both engines: the larger numbers are given."""
    from prism.engine.spark_iceberg import static_table

    found = []
    with catalog.engine_session(settings) as engine:
        found.append(engine.count_versions(spec.layer, spec.model))
    if (tbl := static_table(settings, spec.layer, spec.model)) is not None and tbl.current_snapshot() is not None:
        found.append(model_history.count(settings, tbl))
    tables = [f for f in found if f is not None]
    return {"readers": [u.removeprefix("model ") for u in model_users(settings, spec.domain, spec.model) if u.startswith("model ")],
            "keeps": any(old is not None for _, old in tables), "rows": max((n for n, _ in tables), default=0),
            "old": max((old or 0 for _, old in tables), default=0)}


def history(settings: Settings, domain: str, model: str) -> dict[str, Any]:
    return history_options(settings, domain, load_model(settings, domain, model)[0].model_dump(mode="json"))


def history_options(settings: Settings, domain: str, data: dict[str, Any]) -> dict[str, Any]:
    """What the Models page shows beside Keep history: the table now, and the columns PRISM proposes to leave out."""
    try:
        about = history_of(settings, load_model(settings, domain, str(data.get("model") or ""))[0])
    except (catalog.NotFound, ModelError, ValidationError):  # not saved yet
        about = {"readers": [], "keeps": False, "rows": 0, "old": 0}
    return {**about, **model_history.proposed(settings, domain, data)}


def link_options(settings: Settings, domain: str, data: dict[str, Any]) -> dict[str, Any]:
    """For the model form (D216): the name PRISM proposes for the surrogate key, and each base or master model that this one can
    point to. `data` has the columns of the model as the form shows them. `on`: the key column there -> the column here that PRISM
    proposes, or '' when it finds none."""
    here = [(str(c.get("name")), str(c.get("type") or "")) for c in data.get("columns") or []]
    models = []
    for name in model_names(settings, domain):
        if name == data.get("model"):
            continue
        try:
            spec = surrogate_keys.published_first(settings, domain, name)
        except (catalog.NotFound, ModelError, ValidationError):
            continue
        if spec.layer == "mart":
            continue
        types = {c.name: c.type for c in spec.columns}
        fits = {k: [c for c, t in here if t and surrogate_keys.fits(t, types.get(k, "string"))] for k in spec.key}
        found = {p["right"]: p["left"].partition(".")[2] for k in spec.key
                 for p in suggest_join_keys([("m", {"name": c}) for c in fits[k]], [], [k])}
        models.append({"model": name, "layer": spec.layer, "surrogate_key": spec.surrogate_key, "keeps_history": spec.keeps_history,
                       "on": {k: found.get(k, "") for k in spec.key}, "fits": fits})
    return {"surrogate_key": f"{data.get('model') or 'model'}_sk", "models": models}


def versions_of_row(settings: Settings, domain: str, model: str, key_hash: str, engine: str | None = None) -> dict[str, Any]:
    """Every version of one row of a model's table, the latest first."""
    spec, _ = load_model(settings, domain, model)
    if catalog.resolve_engine(settings, engine) == "spark":  # read without a JVM (D66)
        from prism.engine.spark_iceberg import static_table

        tbl = static_table(settings, spec.layer, spec.model)
        table = model_history.versions_of(settings, tbl, key_hash) if tbl is not None else None
    else:
        with catalog.engine_session(settings) as eng:
            table = eng.versions_of(spec.layer, spec.model, key_hash)
    if table is None:
        return {"columns": [], "history": [], "rows": []}
    number = surrogate_keys.version_column(spec.surrogate_key) if spec.surrogate_key else ""
    history = [c for c in (*model_history.names(settings), number) if c in table.column_names]
    return {"columns": table.column_names, "history": history, "rows": _rows(table)}


def _check_change_list_names(settings: Settings, domain: str, spec: ModelSpec) -> None:
    """No model of the same layer may have the name of another one's change list, `<model>_changes` (D196)."""
    listed = spec.model.removesuffix(change_list.SUFFIX)
    pairs = [(listed, None)] if listed != spec.model else []
    if keeps_change_list(spec):
        pairs.append((spec.model, change_list.table_name(spec.model)))
    names = set(model_names(settings, domain))
    for owner, taken in pairs:
        other = taken or owner
        if other not in names:
            continue
        found, _ = load_model(settings, domain, other)
        if found.layer == spec.layer and (taken or keeps_change_list(found)):
            raise ModelError(f"The change list of {owner} is the table {spec.layer}.{change_list.table_name(owner)}, so "
                             "no model can have that name. Give one of them another name")


def _check_tables(settings: Settings, engine, spec: ModelSpec) -> None:
    """Before a run writes: a link to a version finds versions that stay, the model's table is no change list, and its change list
    is no other table. A list stays when the setting is turned off, and a table when its model is deleted, so the names of
    today's models do not tell (D196)."""
    for link in (k for k in spec.links if k.as_of):
        layer = surrogate_keys.published_first(settings, spec.domain, link.model).layer
        if engine.table_columns(layer, link.model) is None:
            raise ModelError(f"The link {link.column} looks for the version at {link.as_of}, and {layer}.{link.model} has no table "
                             f"yet. Run {link.model} first")
    own = engine.table_columns(spec.layer, spec.model)
    if own is not None and change_list.is_list(own):
        raise ModelError(f"The table {spec.layer}.{spec.model} is the change list of "
                         f"{spec.model.removesuffix(change_list.SUFFIX)}. Give this model another name")
    if not spec.keeps_history and engine.table_says(spec.layer, spec.model) is not None:
        raise ModelError(f"The table {spec.layer}.{spec.model} keeps old versions, and this model keeps no history. A run would "
                         "remove them, so nothing is written. Turn on Keep history, or give this model another name")
    name = change_list.table_name(spec.model)
    listed = engine.table_columns(spec.layer, name) if keeps_change_list(spec) else None
    if listed is not None and not change_list.is_list(listed):
        raise ModelError(f"This model keeps its change list in {spec.layer}.{name}, and the table {spec.layer}.{name} is "
                         "not a change list. Give this model another name")


def publish_model(settings: Settings, domain: str, model: str, via_request: str | None = None) -> dict[str, Any]:
    """Publish the draft. It must build: the published spec always carries its target columns. While a request
    is changing the model, only that request's approval publishes it (via_request)."""
    from prism.core import change_requests  # it imports this module

    open_req = change_requests.open_request_for(settings, domain, model)
    if open_req is not None and open_req["id"] != via_request:
        raise ModelError(change_requests.publish_refusal(settings, domain, model) or "")
    p = _paths(settings, domain, model)
    if not p["draft"].exists():
        raise ModelError(f"model {domain}.{model} has no draft to publish")
    _guard(settings, domain, model, "publish")
    spec = _read(p["draft"])
    _check_key_change(settings, spec)  # a link can be newer than the draft
    try:
        columns = target_columns(settings, spec)
    except (ModelError, catalog.NotFound) as exc:
        raise ModelError(f"cannot publish {model}: it does not build ({exc})") from exc
    previous = next((_read(p[s]) for s in ("published", "baseline") if p[s].exists()), None)
    # Each publish is a new version (D129): the domain repository's branch, the job config and "behind" use it.
    version = previous.spec_version + 1 if previous is not None else spec.spec_version
    # Every published spec is kept by version, so a Live request can be rolled back exactly (D147).
    p["specs"].mkdir(parents=True, exist_ok=True)
    if previous is not None and not (p["specs"] / f"{previous.spec_version}.yaml").exists():
        (p["specs"] / f"{previous.spec_version}.yaml").write_text(dump_model(previous), encoding="utf-8")
    text = dump_model(spec.model_copy(update={"columns": columns, "spec_version": version}))
    p["published"].write_text(text, encoding="utf-8")
    (p["specs"] / f"{version}.yaml").write_text(text, encoding="utf-8")
    p["draft"].unlink()
    with p["versions"].open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"version": version, "published_by": lifecycle.approver_name(),
                             "published_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}) + "\n")
    asset_locks.done(settings, "model", domain, model, "published")
    return model_detail(settings, domain, model)


def model_versions(settings: Settings, domain: str, model: str) -> list[dict[str, Any]]:
    """Who published each version and when (D129); the repository baseline has no entry."""
    path = _paths(settings, domain, model)["versions"]
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def model_version_spec(settings: Settings, domain: str, model: str, version: int) -> ModelSpec | None:
    """The spec as it was published at this version, if PRISM kept it (D147)."""
    path = _paths(settings, domain, model)["specs"] / f"{int(version)}.yaml"
    return _read(path) if path.exists() else None


def version_paths(settings: Settings, domain: str, model: str) -> list[Path]:
    """The files of the versions that PRISM kept."""
    return sorted(_paths(settings, domain, model)["specs"].glob("*.yaml"))


def discard_draft(settings: Settings, domain: str, model: str) -> dict[str, Any] | None:
    p = _paths(settings, domain, model)
    if p["draft"].exists():
        _guard(settings, domain, model, "discard")
        p["draft"].unlink()
        p["earlier"].unlink(missing_ok=True)
        asset_locks.done(settings, "model", domain, model, "draft discarded")
    try:
        return model_detail(settings, domain, model)
    except catalog.NotFound:
        return None


def model_users(settings: Settings, domain: str, model: str) -> list[str]:
    """What reads this model: other models (as an input, or with a link to its key) and workflows (as a node or a wait), by name."""
    from prism.core import workflows  # workflows imports this module

    out = []
    for name in model_names(settings, domain):
        if name == model:
            continue
        for draft in (True, False):  # a run after a load reads the published one (D211)
            try:
                spec, _ = load_model(settings, domain, name, prefer_draft=draft)
            except Exception:  # noqa: BLE001 - an unreadable model uses nothing we can tell
                continue
            if any(i.kind == "model" and i.ref == model for i in spec.inputs) or any(k.model == model for k in spec.links):
                out.append(f"model {name}")
                break
    for name in workflows.workflow_names(settings, domain):
        try:
            wf, _ = workflows.load_workflow(settings, domain, name)
        except Exception:  # noqa: BLE001
            continue
        if any(n.model == model or (n.wait is not None and n.wait.model == model) for n in wf.nodes):
            out.append(f"workflow {name}")
    return out


def delete_model(settings: Settings, domain: str, model: str, actor: str | None = None) -> dict[str, Any]:
    """Delete a model from this workspace (D132).

    The draft, the published copy and the run history go. A model that lives in the repo is hidden in this
    workspace only, as seeded objects are (D76); removing it from a domain repo is a publish pull request. A model
    that another model or a workflow reads is refused, with the readers named. The output table is left as it is.
    """
    spec, _ = load_model(settings, domain, model)  # NotFound for an unknown model
    from prism.core import change_requests, fill_history  # they import this module

    fill_history.wait_for_it(settings, domain, model)

    open_req = change_requests.open_request_for(settings, domain, model)
    if open_req is not None:  # its draft is the request's work (D171)
        raise ModelError(f"{open_req['id']} is changing {model}. Finish or delete {open_req['id']} first.")
    users = model_users(settings, domain, model)
    if users:
        raise ModelError(f"{model} is still used by {', '.join(users)}; remove it there first")
    _guard(settings, domain, model, "delete")
    p = _paths(settings, domain, model)
    local = _local_dir(settings, domain, model)
    if local.exists():
        shutil.rmtree(local)
    hidden = p["baseline"].exists()
    if hidden:
        local_overrides.hide_model(settings, domain, model)
    from prism.core import glossary  # it imports this module

    glossary.forget(settings, domain, [model], model=True)  # what people wrote about its columns (D195)
    from prism.core.run_control import RunControl

    with catalog._run_lock:  # noqa: SLF001 - a check that ends now does not keep its result (D209)
        RunControl(settings.warehouse).forget_day_checks(domain, model, spec.layer)
    verb = "Hid repo model" if hidden else "Deleted model"
    activity.record(settings, "model_deleted", actor, f"{verb} {domain}.{model}", domain=domain, model=model)
    asset_locks.done(settings, "model", domain, model, "deleted")
    return {"model": model, "deleted": True, "hidden_in_workspace": hidden}


# Inputs ------------------------------------------------------------------------------------------

def _loaded_tables(settings: Settings) -> set[str]:
    return {r.get("table") for r in Ledger(settings.warehouse).runs() if r.get("status") not in (None, "failed")}


def input_catalog(settings: Settings, domain: str) -> dict[str, Any]:
    """What the page can pick: every source object (with columns, key and whether data is loaded) and models."""
    loaded = _loaded_tables(settings)
    objects = []
    for spec in (t.in_datalake() for t in catalog.live_tables(settings, domain)):
        name = spec.object
        objects.append({
            "ref": name, "kind": "object", "system": spec.source.system, "connector": spec.source.connector,
            "group": spec.group, "description": spec.description, "key": spec.key,
            "columns": [{"name": c.name, "type": c.type, "description": c.description} for c in spec.columns],
            "data": "datalake" if spec.table_name in loaded else "synthetic",
        })
    models = []
    for m in list_models(settings, domain):
        spec, _ = load_model(settings, domain, m["model"])
        cols = [c.model_dump() for c in spec.columns] or [
            {"name": c.name, "type": "", "description": c.description}
            for c in (spec.build.mapping.columns if spec.build.mapping and spec.build.mode == "mapping" else [])]
        models.append({"ref": m["model"], "kind": "model", "system": f"{spec.layer} model", "connector": "model",
                       "group": spec.layer, "description": spec.description, "key": spec.key, "columns": cols,
                       "keeps_history": spec.keeps_history,
                       "data": "base" if m["last_run"] and m["last_run"]["status"] == "passed" else "preview"})
    return {"objects": objects, "models": models}


def _business_columns(spec: ObjectSpec) -> list[str]:
    return [c.name for c in spec.columns]


def _current_state(con, spec: ObjectSpec, table: pa.Table, settings: Settings) -> pa.Table:
    """Current version per key in the datalake (latest row per key for an append-only table); business columns
    plus batch id and load time."""
    batch, loaded = settings.col("batch_id"), settings.col("load_timestamp")
    cols = [c for c in _business_columns(spec) if c in table.schema.names]
    con.register("__dl", table)
    key = ", ".join(f'"{k}"' for k in spec.key)
    sel = ", ".join(f'"{c}"' for c in cols + [batch, loaded])
    # SCD2 datalake: only current versions (a deleted key has none); an append-only table has no indicator.
    cur, flag = settings.scd2("is_current"), settings.scd2_flags["current"].replace("'", "''")
    where = f"""WHERE ("{cur}" IS NULL OR "{cur}" = '{flag}') """ if cur in table.schema.names else ""
    out = con.sql(f'SELECT {sel} FROM __dl {where}QUALIFY row_number() OVER (PARTITION BY {key} ORDER BY "{loaded}" DESC) = 1'
                      ).to_arrow_table()
    con.unregister("__dl")
    return _utc(_as_table(out))


def _as_table(result: Any) -> pa.Table:
    """DuckDB returns a Table (older) or a RecordBatchReader (newer) from .arrow()."""
    return result.read_all() if hasattr(result, "read_all") else result


def _input_table(settings: Settings, engine, con, domain: str, inp: ModelInput, depth: int,
                 params: dict[str, Any] | None = None, save: int | None = None) -> tuple[pa.Table, str, list[str]]:
    """An input's rows, where they came from, and the spec columns its datalake does not have yet (D158). `save`: a
    model input is read as of this save of its table."""
    table, source, missing = _raw_input(settings, engine, con, domain, inp, depth, save)
    if inp.read == "changes":
        log(f"Input {inp.alias}: read changes locally reads its current rows; LUMEN reads only the rows changed "
            "since this model last ran (Iceberg snapshot ids, D94)")
    if inp.filter and inp.filter.strip():
        sql, bound = model_steps.bind(f"SELECT * FROM __flt WHERE ({inp.filter})", params or {})
        con.register("__flt", table)
        try:
            table = _utc(_as_table(con.sql(sql, params=bound or None).to_arrow_table()))
        except _duckdb().Error as exc:
            raise ModelError(f"input {inp.alias}: filter does not run: {_clean(exc)}") from exc
        finally:
            con.unregister("__flt")
    return table, source, missing


def _object_rows(con, spec: ObjectSpec, dl: pa.Table | None, read: str,
                 settings: Settings) -> tuple[pa.Table | None, list[str]]:
    """An object's datalake rows as a model reads them: every version for `read: history`, else the current
    version per key, with every column of the published spec (D158). (None, []) when the table is missing or
    empty; else the rows and the spec columns no loaded file has brought yet. `spec` is the whole spec: a column that
    stays in staging can have old values in the table, and a model does not get them (D182)."""
    if dl is None or not dl.num_rows:
        return None, []
    dl = dl.drop_columns([n for n in left_out(spec) if n in dl.schema.names])
    spec = spec.in_datalake()
    rows = _utc(dl) if read == "history" else _current_state(con, spec, dl, settings)
    return _with_spec_columns(rows, spec)


def left_out(spec: ObjectSpec) -> list[str]:
    """The columns of an object that stay in staging only (D182)."""
    return [c.name for c in spec.columns if c.staging_only]


def not_loaded_columns(spec: ObjectSpec, names: list[str]) -> list[str]:
    """The published spec's columns that a datalake table does not have yet, in spec order."""
    have = set(names)
    return [c.name for c in spec.columns if c.name not in have]


def _with_spec_columns(table: pa.Table, spec: ObjectSpec) -> tuple[pa.Table, list[str]]:
    """Every column of the object's published spec, even one that no loaded file has brought yet (D158): it reads
    blank, the way Iceberg reads a column added after the rows were written. A model written against the latest
    spec then runs before (or without) a file that has the new column. Returns the table and the names filled."""
    missing = not_loaded_columns(spec, table.schema.names)
    if not missing:
        return table, []
    types = {c.name: arrow_type(c.type) for c in spec.columns}
    for name in missing:
        table = table.append_column(pa.field(name, types[name]), pa.nulls(table.num_rows, types[name]))
    order = [c.name for c in spec.columns]
    return table.select(order + [n for n in table.schema.names if n not in types]), missing


def missing_columns_warning(inp: dict[str, Any], engine_name: str) -> dict[str, Any]:
    """A build warning for an input with spec columns its datalake does not have yet (D158), in plain words."""
    cols = inp["missing_columns"]
    names = ", ".join(cols)
    one = len(cols) == 1
    it, them = ("this column", "it") if one else ("these columns", "them")
    blank = "is blank" if one else "are blank"
    if engine_name == "spark":
        where = f"{inp['ref']} on Spark does not have {names} yet, so {them} {blank} in this run."
        fix = f"A file with {it} was loaded only on the local engine. Run that file on Spark to fill {them}."
    else:
        where = f"The datalake for {inp['ref']} does not have {names} yet, so {them} {blank} in this run."
        fix = f"No file with {it} has been loaded yet. Load one to fill {them}."
    return {"kind": "missing_columns", "input": inp["alias"], "columns": cols, "message": f"{where} {fix}"}


def sample_input(settings: Settings, spec: ObjectSpec) -> pa.Table:
    """An object's synthetic sample as a model input: its business columns plus the batch id and load time that
    every datalake input carries, so model SQL that orders by the load time runs before the object has data, on
    either engine (D128)."""
    table = sample_table(spec)
    batch, loaded = settings.col("batch_id"), settings.col("load_timestamp")
    if batch not in table.schema.names:
        table = table.append_column(pa.field(batch, pa.string()), pa.array(["synthetic"] * table.num_rows, pa.string()))
    if loaded not in table.schema.names:
        ts = pa.timestamp("us", tz="UTC")
        table = table.append_column(pa.field(loaded, ts), pa.array([SAMPLE_LOADED_AT] * table.num_rows, ts))
    return table


SAMPLE_SOURCE = "synthetic"
SPARK_ONLY_SOURCE = "spark datalake (not loaded on the local engine yet)"


def _spark_datalake(settings: Settings, spec: ObjectSpec) -> pa.Table | None:
    """An object's Spark datalake table read without Java (D164), or None when Spark has not loaded it or it cannot
    be read here."""
    from prism.engine.spark_iceberg import read_static

    try:
        return read_static(settings, "datalake", spec.table_name)
    except Exception as exc:  # noqa: BLE001 - an unreadable Spark table means the local engine has no rows for it
        log(f"Could not read the Spark datalake table {spec.table_name} without Spark: {_clean(exc)}")
        return None


COMPUTED_FROM_SAMPLE = "computed from sample rows of "


def _computed_source(info: list[dict[str, Any]]) -> str:
    """Where a model input built here got its rows: "computed", or computed from the sample rows of objects that no
    engine has loaded (D164), named so the build that reads it can say which objects need data."""
    sample = sample_inputs(info)
    return COMPUTED_FROM_SAMPLE + ", ".join(sample) if sample else "computed"


def sample_inputs(info: list[dict[str, Any]]) -> list[str]:
    """The objects a build read as sample rows because no engine has loaded them, directly or through a model it
    built on the way (D164), each once in order."""
    out: list[str] = []
    for i in info or []:
        source = str(i.get("source") or "")
        if source == SAMPLE_SOURCE:
            names = [i["ref"]]
        elif source.startswith(COMPUTED_FROM_SAMPLE):
            names = source.removeprefix(COMPUTED_FROM_SAMPLE).split(", ")
        else:
            names = []
        out += [n for n in names if n not in out]
    return out


LIVE_SOURCE = "datalake and the rows that wait in staging"


def _with_waiting(settings: Settings, engine, spec: ObjectSpec) -> tuple[Any, Any, str] | None:
    """What a live mart reads of an object when rows wait in staging (D212): the datalake table, the waiting rows, and the SQL
    over both. None when no row waits."""
    try:
        found = waiting.read(settings, engine, spec)
    except (waiting.KeepsChanging, waiting.RowsGone) as exc:
        raise ModelError(str(exc)) from exc
    if found is None:
        return None
    lake, rows, blanks = found
    names = [getattr(t, "column_names", None) or t.columns for t in (lake, rows)]
    return lake, rows, waiting.current_rows_sql(settings, spec, *names, blanks)


def _raw_input(settings: Settings, engine, con, domain: str, inp: ModelInput,
               depth: int, save: int | None = None) -> tuple[pa.Table, str, list[str]]:
    if inp.kind == "object":
        spec = catalog.load_table_spec(settings, domain, inp.ref)
        if inp.read == "live" and (parts := _with_waiting(settings, engine, spec)):
            con.register("__lake", parts[0]), con.register("__waiting", parts[1])
            rows = _utc(_as_table(con.sql(parts[2]).to_arrow_table()))
            con.unregister("__lake"), con.unregister("__waiting")
            return _with_spec_columns(rows, spec.in_datalake())[0], LIVE_SOURCE, not_loaded_columns(spec.in_datalake(), rows.schema.names)
        rows, missing = _object_rows(con, spec, engine.load_arrow("datalake", spec.table_name), inp.read, settings)
        if rows is not None:
            return rows, "datalake history" if inp.read == "history" else "datalake", missing
        rows, missing = _object_rows(con, spec, _spark_datalake(settings, spec), inp.read, settings)
        if rows is not None:  # loaded only on Spark: read its rows, as Spark reads local rows (D128, D164)
            return rows, SPARK_ONLY_SOURCE, missing
        return sample_input(settings, spec.in_datalake()), SAMPLE_SOURCE, []
    mspec = _behind_spec(settings, engine, domain, inp.ref)
    if depth >= MAX_DEPTH:
        raise ModelError(f"models nest more than {MAX_DEPTH} deep (is there a cycle through {inp.ref}?)")
    # The rows of a past day are worked out again. A link reads all versions, and looks for the one of its time (D217)
    built = engine.load_arrow(mspec.layer, mspec.model, save, versions=True) if not engine.from_inputs or inp.read == "history" else None
    if built is not None and built.num_rows:  # with history all its rows can be old versions, and it is still the table to read
        if inp.read != "history":
            return engine.load_arrow(mspec.layer, mspec.model, save), f"{mspec.layer} table", []
        return _versions(settings, domain, inp.ref, built), f"{mspec.layer} table, every version", []
    inner = _build_behind(settings, engine, mspec, depth)
    rows = _versions(settings, domain, inp.ref, inner["output"]) if inp.read == "history" else inner["output"]
    return rows, _computed_source(inner["inputs"]), []


class BehindFailed(ModelError):
    """A model behind this one gives no rows that its own run would write (D217)."""


def _behind_spec(settings: Settings, engine, domain: str, ref: str) -> ModelSpec:
    """The past is built with the published models (D217)."""
    return surrogate_keys.published_first(settings, domain, ref) if engine.from_inputs else load_model(settings, domain, ref)[0]


def _build_behind(settings: Settings, engine, spec: ModelSpec, depth: int) -> dict[str, Any]:
    """The rows of a model that another one reads, when they are not read from its table. For a past day these must be rows that
    its run would have written (D217)."""
    built = _build(settings, engine, spec, depth + 1)
    if not engine.from_inputs:
        return built
    if why := why_not_written(spec, built):
        raise BehindFailed(f"{spec.model}: {why['message']}")
    if (rows := built["output"]).num_rows > rows.select(spec.key).group_by(spec.key).aggregate([]).num_rows:
        raise BehindFailed(f"{spec.model} gives a key more than once, and its table has only one row for each key")
    return built


def _versions(settings: Settings, domain: str, ref: str, rows: pa.Table) -> pa.Table:
    """The rows of a model as every version, also when it keeps none yet, with the numbers that a link looks for (D216)."""
    return surrogate_keys.filled(settings, surrogate_keys.published_first(settings, domain, ref), model_history.as_versions(settings, rows))


def _input_schema(settings: Settings, domain: str, inp: ModelInput, spec: ModelSpec | None = None) -> pa.Schema:
    """The columns an input will have, without reading data: for planning a multi-step model's SQL. `spec`: the model behind
    the input, when it is not the saved one."""
    if inp.kind == "object":
        spec = catalog.load_table_spec(settings, domain, inp.ref).in_datalake()
        if inp.read == "history":  # every version, with the columns that say when it was current
            with catalog.engine_session(settings) as engine:
                return engine.schema(spec, "datalake")
        ts = pa.timestamp("us", tz="UTC")
        return pa.schema([pa.field(c.name, arrow_type(c.type)) for c in spec.columns]
                         + [pa.field(settings.col("batch_id"), pa.string()),
                            pa.field(settings.col("load_timestamp"), ts)])
    live = inp.read == "live"  # it has no save, so it has no columns that a run writes
    mspec = spec or (live_model.followed(settings, domain, inp.ref) if live else load_model(settings, domain, inp.ref)[0])

    def written(schema: pa.Schema, of: ModelSpec) -> pa.Schema:
        if live:
            return schema
        if inp.read != "history":
            return _with_written_columns(schema, of)
        more = model_history.fields(settings)
        if key := (to := surrogate_keys.published_first(settings, domain, inp.ref)).surrogate_key:  # as a link reads it (D216)
            schema = pa.schema([f for f in schema if f.name != key])
            more += [pa.field(key, pa.string() if to.surrogate_key_type == "text" else pa.int64()),
                     pa.field(surrogate_keys.version_column(key), pa.int64())]
        return pa.schema([*_with_written_columns(schema, of), *more])

    if mspec.columns:
        fields = []
        for c in mspec.columns:
            try:
                fields.append(pa.field(c.name, arrow_type(c.type)))
            except Exception:  # noqa: BLE001 - an unusual type plans as text
                fields.append(pa.field(c.name, pa.string()))
        return written(pa.schema(fields), mspec)
    with catalog.engine_session(settings) as engine:
        return written(_build(settings, engine, mspec)["output"].schema, mspec)


def _with_written_columns(schema: pa.Schema, spec: ModelSpec) -> pa.Schema:
    """A model's table also has the columns a run writes (key_hash, record_hash with a load block, created_ts,
    updated_ts), and models that read it may use them."""
    ts = pa.timestamp("us", tz="UTC")
    extra = [pa.field("key_hash", pa.string())]
    if spec.load is not None:
        extra.append(pa.field("record_hash", pa.string()))
    extra += [pa.field("created_ts", ts), pa.field("updated_ts", ts)]
    return pa.schema(list(schema) + [f for f in extra if f.name not in schema.names])


def _display_sql(sql: str) -> str:
    """Readable SQL with parameters written as in the spec (:name); the formatter writes DuckDB's $name."""
    return re.sub(r"\$([A-Za-z_][A-Za-z0-9_]*)", r":\1", format_sql(model_steps.to_duckdb_params(sql)))


def with_keys(settings: Settings, spec: ModelSpec) -> ModelSpec:
    """The model as it runs, with its surrogate key, its links (D216) and the columns of its code lists (D218) in the SQL."""
    try:
        return surrogate_keys.with_keys(settings, spec)
    except surrogate_keys.LinkError as exc:
        raise ModelError(str(exc)) from exc


def _check_keys(settings: Settings, spec: ModelSpec) -> None:
    """The surrogate key, the links and the code lists fit the columns that the SQL gives. SQL that does not run is refused elsewhere."""
    if not surrogate_keys.adds_columns(spec):
        return
    try:
        with _empty_inputs(settings, spec) as con:
            params = model_steps.resolve_params(spec)
            sql = _compile_steps(con, spec, params)["sql"] if spec.build.mode == "steps" else model_sql(spec)
            duck, bound = model_steps.bind(f"SELECT * FROM (\n{sql}\n) AS __parts LIMIT 0", params)
            given = dict(_types_of(_as_table(con.sql(duck, params=bound or None).to_arrow_table())))
    except (ModelError, catalog.NotFound, model_steps.StepError, _duckdb().Error):
        return
    try:
        surrogate_keys.check_columns(settings, spec, given)
    except surrogate_keys.LinkError as exc:
        raise ModelError(str(exc)) from exc


@contextmanager
def _empty_inputs(settings: Settings, spec: ModelSpec) -> Iterator[Any]:
    """DuckDB with the inputs of a model, without rows. An input that is read live has only the columns of its model."""
    con = _connect()
    try:
        for inp in spec.inputs:
            con.register(inp.alias, _input_schema(settings, spec.domain, inp).empty_table())
        _lock(con)
        yield con
    finally:
        con.close()


def planned_sql(settings: Settings, spec: ModelSpec) -> str:
    """The model's SQL as it will run. A multi-step model is compiled over empty inputs with the right columns."""
    try:
        spec = with_keys(settings, spec)
    except ModelError as exc:
        logging.getLogger("prism").info("model %s.%s has a key or a link that cannot be made: %s", spec.domain, spec.model, exc)
    if spec.build.mode != "steps":
        return model_sql(spec)
    con = _connect()
    try:
        for inp in spec.inputs:
            con.register(inp.alias, _input_schema(settings, spec.domain, inp).empty_table())
        return _compile_steps(con, spec, model_steps.resolve_params(spec))["sql"]
    except (ModelError, catalog.NotFound, model_steps.StepError) as exc:
        logging.getLogger("prism").info("model %s.%s does not plan: %s", spec.domain, spec.model, exc)
        return ""
    finally:
        con.close()


def sql_parts(settings: Settings, domain: str, data: dict[str, Any], edit: dict[str, Any] | None = None
              ) -> dict[str, Any]:
    """The model's SQL as parts for the Visual tab and its flow diagram (D197), for a model that may not be saved or
    complete yet. With `edit`, the SQL is changed first; only a model written in SQL can be changed here.

    `sql` is the SQL shown, `blocks` its parts, `problem` why it cannot be drawn, and `build_error` what the engine
    says about it over empty inputs, so a wrong column name shows at once."""
    build = data.get("build") or {}
    raw = [i for i in data.get("inputs") or [] if i.get("ref") and i.get("alias")]
    aliases = [str(i["alias"]) for i in raw]
    out: dict[str, Any] = {"sql": "", "blocks": [], "problem": None, "build_error": None}
    if edit is not None and build.get("mode") != "sql":
        raise ModelError("Only a model written in SQL can be changed here")
    try:
        if build.get("mode") == "mapping":
            mapping = build.get("mapping") or {}
            if not mapping.get("columns"):
                return out
            build = {"mode": "sql", "sql": compile_mapping(Mapping.model_validate(mapping))}
        if edit is None and (not raw or (build["mode"] == "sql" and not (build.get("sql") or "").strip())):
            return {**out, "sql": build.get("sql") or ""}
        # Only what the SQL needs: a key or a test that is not filled in yet must not hide the picture.
        spec = ModelSpec.model_validate({
            "domain": domain, "model": "sql_parts", "layer": "mart", "key": ["any"], "build": build, "params": data.get("params") or [],
            "inputs": [{k: i[k] for k in ("ref", "alias", "kind", "read") if i.get(k)} for i in raw]})
    except ValidationError as exc:
        problem = validation_errors(exc)[0]["message"]
        if edit is not None:  # never answer an edit with SQL that is not there
            raise ModelError(problem) from exc
        return {**out, "problem": problem}
    if edit is not None:
        try:
            changed = sql_view.change(spec.build.sql or "", aliases, edit)
        except sql_view.ViewError as exc:
            raise ModelError(str(exc)) from exc
        spec = spec.model_copy(update={"build": Build(mode="sql", sql=changed)})
    out["sql"], out["build_error"] = _planned(settings, spec)
    if out["sql"]:
        try:
            out["blocks"] = sql_view.read(out["sql"], aliases)
            if spec.build.mode == "steps":  # the SQL ends with SELECT * from the output step: that step is the result
                out["blocks"].pop()
                out["blocks"][-1]["id"] = sql_view.RESULT
        except sql_view.ViewError as exc:
            out["problem"] = str(exc)
    return out


def _planned(settings: Settings, spec: ModelSpec, live: bool = False) -> tuple[str, str | None]:
    """The model's SQL and what is wrong with it, tried over empty inputs with the right columns. `live`: its inputs that are
    models are worked out in the same run, so they have no columns that a run writes (D211)."""
    try:
        spec = with_keys(settings, spec)
    except ModelError as exc:
        return "" if spec.build.mode == "steps" else model_sql(spec), str(exc)
    sql = "" if spec.build.mode == "steps" else model_sql(spec)
    con = _connect()
    try:
        for inp in spec.inputs:
            read = inp.model_copy(update={"read": "live"}) if live and inp.kind == "model" else inp
            con.register(inp.alias, _input_schema(settings, spec.domain, read).empty_table())
        _lock(con)
        params = model_steps.resolve_params(spec)
        if spec.build.mode == "steps":
            sql = _compile_steps(con, spec, params)["sql"]
        model_steps.check_params(spec, sql)
        check_select(model_steps.to_duckdb_params(sql))
        duck, bound = model_steps.bind(f"SELECT * FROM (\n{sql}\n) AS __parts LIMIT 0", params)
        con.sql(duck, params=bound or None).columns  # noqa: B018 - reading the columns makes DuckDB check the names
    except (ModelError, catalog.NotFound, model_steps.StepError) as exc:
        return sql, str(exc)
    except _duckdb().Error as exc:
        return sql, _clean(exc)
    finally:
        con.close()
    return sql, None


def spark_compiled(settings: Settings, spec: ModelSpec) -> dict[str, Any]:
    """The model as LUMEN runs it on Spark (D155), compiled by the same code Verify runs, so the two never differ:
    the whole model as one Spark SQL query (steps as common table expressions ending with the output step), each
    input's filter and each active business rule as Spark SQL conditions, and the step names in order. Parameters
    stay `:name`, for Spark's named arguments. Steps marked `compute: athena` are left out of the query: the
    Spark phase reads them by name, as the scratch tables the Athena phase writes (D103). Raises ModelError when
    any part does not compile. A live input (D211) is already SQL here, so the job reads only objects and saved tables.
    `key_tests` counts the keys that a model behind it gives more than once, and `live` has the SQL for rows that wait in
    staging (D213). `history`, `keys` and `checks` are for a model that keeps versions or has columns that PRISM adds (D219)."""
    from prism.core import history_job  # it imports job_bundle, which must not need this module first

    try:
        _check_mapping(spec)
        written, (spec, _, repeats) = spec, live_model.expand(settings, spec)
        added = history_job.compiled(settings, written)
    except surrogate_keys.LinkError as exc:
        raise ModelError(str(exc)) from exc
    try:
        params = model_steps.resolve_params(spec)
    except model_steps.StepError as exc:
        raise ModelError(str(exc)) from exc
    steps: list[str] = []
    if spec.build.mode == "steps":
        con = _connect()
        try:
            for inp in spec.inputs:
                con.register(inp.alias, _input_schema(settings, spec.domain, inp).empty_table())
            plan = _compile_steps(con, spec, params)
        except catalog.NotFound as exc:
            raise ModelError(f"an input is missing: {exc}") from exc
        finally:
            con.close()
        athena = {st.name for st in spec.build.steps if st.compute == "athena"}
        steps = [name for name in plan["compiled"] if name not in athena]
        sql = model_steps.chain_sql(plan["compiled"], spec.build.output or "", only=steps)
        stages = spark_stages(spec, plan["compiled"], steps)
    else:
        _check_mapping(spec)
        sql = model_sql(spec)
        try:
            model_steps.check_params(spec, sql)
        except model_steps.StepError as exc:
            raise ModelError(str(exc)) from exc
        check_select(model_steps.to_duckdb_params(sql))
    inputs = []
    for inp in spec.inputs:
        flt = (_spark_condition(spec, inp.filter, f"input {inp.alias}: filter")
               if inp.filter and inp.filter.strip() else None)
        inputs.append({"alias": inp.alias, "filter": flt, "filter_params": _places(flt or "", inp.filter or "")})
    rules = []
    for r in spec.tests.business:
        if r.status == "active":
            rule = _spark_condition(spec, r.rule, f"rule {r.name}")
            rules.append({"name": r.name, "rule": rule, "rule_params": _places(rule, r.rule)})
    text = with_hints(spec, spark_sql(model_steps.to_duckdb_params(sql)), steps)
    places = _places(text, sql)
    if spec.build.mode != "steps":
        stages = [{"name": spec.model, "steps": [], "sql": text, "sql_params": places, "keep": "none",
                   "storage": None, "release": []}]
    used = {m["name"] for m in places}
    key_tests = []
    for ref, text_of in repeats.items():
        test = spark_sql(model_steps.to_duckdb_params(text_of))
        key_tests.append({"model": ref, "sql": test, "sql_params": _places(test, text_of)})
    live = live_job.blocks(settings, spec)
    used |= {m["name"] for t in key_tests for m in t["sql_params"]}
    used |= {m["name"] for i in inputs for m in i["filter_params"]} | {m["name"] for r in rules for m in r["rule_params"]}
    types = model_steps.param_types(spec)
    return {"dialect": "spark", "sql": text, "sql_params": places, "steps": steps, "stages": stages,
            "inputs": inputs, "rules": rules, "params": {name: types[name] for name in sorted(used)},
            **({"key_tests": key_tests} if key_tests else {}), **({"live": live} if live else {}),
            **({"changed_rows": _spark_changed_rows(settings, spec)} if spec.load and spec.load.rebuild == "changed" else {}), **added}


def _spark_changed_rows(settings: Settings, spec: ModelSpec) -> dict[str, Any]:
    """What LUMEN needs to build only the touched rows (D192, docs/changed-rows.md), in Spark SQL. `touches` is a query in
    which the input's alias stands for all versions of its changed rows. The other texts are conditions on a row `i`,
    one for each set of touched keys; the set is read by its name."""
    try:
        plan = changed_rows_plan(settings, spec)
    except changed_rows.CannotRebuild as exc:
        raise ModelError(f"it cannot build only its changed rows: {exc}") from exc

    def condition(text: str | None) -> str | None:
        return None if text is None else spark_sql(f"SELECT 1 WHERE {text}").split("WHERE", 1)[1].strip()

    return {"key": list(spec.key), "change_list": f"{spec.layer}.{change_list.table_name(spec.model)}",
            "full_every": spec.load.full_every or FULL_EVERY, "limit": changed_rows.limit(settings),
            "few_rows": changed_rows.FEW_ROWS, "params": plan.params,
            "sets": {name: {"inputs": aliases, "columns": plan.input(aliases[0]).columns, "rows": condition(plan.rows[name])}
                     for name, aliases in plan.sets.items()},
            "inputs": [{"alias": i.alias, "on_change": i.on_change, "touches": spark_sql(i.touches) if i.touches else None,
                        "filters": {name: condition(text) for name, text in i.filters.items()}} for i in plan.inputs]}


def spark_stages(spec: ModelSpec, compiled: dict[str, str], steps: list[str]) -> list[dict[str, Any]]:
    """The model as stages LUMEN runs one after another (D156), so one big job is not one huge query. Each stage is
    one Spark SQL query over the inputs and the earlier stages (read by name as temporary views), with its steps as
    nested subqueries and its hints written in; then how its rows are kept (none, cache, persist, checkpoint or
    table) and which earlier kept stages can be let go once its rows are worked out: right after it when it is a
    checkpoint or table stage (those work their rows out at once), else after the output is written, for the last
    stage. Stages that are worked out lazily (none, cache, persist) are looked through to the stages that read
    them, so a kept stage stays until nothing left to run still needs it. The last stage is the model's output. Parameters are marked as in the one-query SQL (D155).

    A stage's SQL has no WITH: its steps are nested subqueries. Spark 4.1 fails (INTERNAL_ERROR, an unresolved
    exprId in InlineCTE) when one query reads two DataFrame views built from WITH queries and one reads the other,
    and a SQL view built from a WITH query never matches its cache (each read makes new CTE ids)."""
    by = {st.name: st for st in spec.build.steps}
    groups = model_steps.stage_groups(spec, steps)
    reads = model_steps.step_reads(spec)
    stage_of = {n: i for i, grp in enumerate(groups) for n in grp}
    direct = [{stage_of[r] for n in grp for r in reads[n] if r in stage_of and stage_of[r] != i}
              for i, grp in enumerate(groups)]
    eager = {i for i, grp in enumerate(groups) if by[grp[-1]].kept() in ("checkpoint", "table")}
    release_at: dict[int, list[str]] = {}
    for k, grp in enumerate(groups):
        if by[grp[-1]].kept() == "none":
            continue
        # A stage that is not checkpoint or table is worked out lazily, when a stage that reads it is, so look
        # through it to its own readers. A kept stage can go once every stage that ends up reading it has run.
        todo, seen = [i for i, d in enumerate(direct) if k in d], set()
        while todo:
            i = todo.pop()
            if i not in seen:
                seen.add(i)
                if i not in eager:
                    todo += [j for j, d in enumerate(direct) if i in d]
        if seen:
            release_at.setdefault(max(seen), []).append(grp[-1])
    out = []
    for i, grp in enumerate(groups):
        name = grp[-1]
        duck = model_steps.chain_sql(compiled, name, only=grp)
        text = without_ctes(with_hints(spec, spark_sql(model_steps.to_duckdb_params(duck)), grp))
        keep = by[name].kept()
        out.append({"name": name, "steps": grp, "sql": text, "sql_params": _places(text, duck), "keep": keep,
                    "storage": (by[name].storage or "memory_and_disk") if keep == "persist" else None,
                    "release": sorted(release_at.get(i, []))})
    return out


RANDOM_FUNCTIONS = {"rand", "random", "randn", "uuid", "shuffle", "monotonically_increasing_id"}


def without_ctes(text: str) -> str:
    """Spark SQL with every WITH written out as nested subqueries, innermost first, each read of a step replaced by
    its query under the same name. Spark inlines such steps the same way when it plans a WITH query, so the rows do
    not change. A step that uses a random value and is read twice would be worked out twice with different values,
    so it is refused: keeping it (cache) makes it its own stage."""
    import sqlglot
    from sqlglot import exp

    def random(body: exp.Expression) -> bool:
        return any(isinstance(n, (exp.Rand, exp.Randn, exp.Uuid)) or (
            isinstance(n, exp.Anonymous) and str(n.this).lower() in RANDOM_FUNCTIONS) for n in body.walk())

    def inline(query: exp.Expression) -> exp.Expression:
        with_ = query.args["with_"]
        defs: dict[str, exp.Expression] = {}
        uses: dict[str, int] = {}

        def swap(n: exp.Expression) -> exp.Expression:
            if isinstance(n, exp.Table) and not n.db and n.name in defs:
                uses[n.name] = uses.get(n.name, 0) + 1
                return exp.Subquery(this=defs[n.name].copy(),
                                    alias=exp.TableAlias(this=exp.to_identifier(n.alias_or_name)))
            return n

        for cte in with_.expressions:
            defs[cte.alias] = cte.this.copy().transform(swap)
        query = query.copy()
        query.set("with_", None)
        query = query.transform(swap)
        twice = [name for name, n in uses.items() if n > 1 and random(defs[name])]
        if twice:
            raise ModelError(f"step {twice[0]} uses a random value and is read twice. "
                             "Set Keep rows to cache on it, so both reads get the same rows.")
        return query

    tree = sqlglot.parse_one(text, read="spark")
    if tree.find(exp.With) is None:
        return text
    while True:  # innermost WITH first, so an inner name never meets an outer step of the same name
        withs = [w for w in tree.find_all(exp.With) if not any(x is not w for x in w.parent.find_all(exp.With))]
        if not withs:
            return tree.sql(dialect="spark", pretty=True)
        target = withs[0].parent
        new = inline(target)
        if target is tree:
            tree = new
        else:
            target.replace(new)


def with_hints(spec: ModelSpec, text: str, steps: list[str]) -> str:
    """Spark SQL with each step's hints (D156) written into its common table expression: BROADCAST on the query
    that joins the named input or step, REPARTITION or COALESCE on the step's own query. Text with no hints comes
    back unchanged. Raises ModelError when a broadcast names something the step does not read."""
    import sqlglot
    from sqlglot import exp

    hinted = {st.name: st.hints for st in spec.build.steps
              if st.name in steps and st.hints is not None and not st.hints.empty()}
    if not hinted:
        return text
    tree = sqlglot.parse_one(text, read="spark")
    with_ = tree.args.get("with_") or tree.args.get("with")
    ctes = {c.alias: c for c in (with_.expressions if with_ else [])}

    def add(select, hint) -> None:
        old = select.args.get("hint")
        select.set("hint", exp.Hint(expressions=[*(old.expressions if old else []), hint]))

    for name, hints in hinted.items():
        cte = ctes.get(name)
        if cte is None:  # pragma: no cover - every step of a stage is one of its common table expressions
            continue
        body = cte.this
        for target in hints.broadcast:
            found = [t for t in body.find_all(exp.Table)
                     if target in (t.name, t.alias_or_name) and t.parent_select is not None]
            if not found:
                raise ModelError(f"step {name}: broadcast {target} is not joined in this step")
            for t in found:  # Spark matches the hint on the name the query uses, so an alias when there is one
                add(t.parent_select, exp.Anonymous(this="BROADCAST", expressions=[exp.to_identifier(t.alias_or_name)]))
        spread = None
        if hints.repartition is not None:
            args = ([exp.Literal.number(hints.repartition.partitions)] if hints.repartition.partitions else [])
            spread = exp.Anonymous(this="REPARTITION", expressions=args + [exp.column(c) for c in hints.repartition.by])
        elif hints.coalesce is not None:
            spread = exp.Anonymous(this="COALESCE", expressions=[exp.Literal.number(hints.coalesce)])
        if spread is not None:
            if not isinstance(body, exp.Select):
                body = exp.select("*").from_(body.subquery("__hint"))
                cte.set("this", body)
            add(body, spread)
    return tree.sql(dialect="spark", pretty=True)


def _places(spark_text: str, source: str) -> list[dict[str, Any]]:
    """Where each parameter sits in Spark SQL text (D155), checked against the parameters the source text uses, so
    a conversion that lost or changed one is caught at publish."""
    places = model_steps.spark_markers(spark_text)
    if {m["name"] for m in places} != set(model_steps.params_used(source)):
        raise ModelError("the parameters changed when the SQL was turned into Spark SQL: "
                         f"{', '.join(':' + n for n in model_steps.params_used(source)) or 'none'} became "
                         f"{', '.join(':' + m['name'] for m in places) or 'none'}")
    return places


def _spark_condition(spec: ModelSpec, text: str, what: str) -> str:
    """A DuckDB condition (an input filter or a business rule) as a Spark SQL condition, parameters as `:name`."""
    import sqlglot
    from sqlglot import exp

    try:
        model_steps.check_params(spec, text)
    except model_steps.StepError as exc:
        raise ModelError(f"{what}: {exc}") from exc
    try:
        tree = sqlglot.parse_one(f"SELECT * FROM __t WHERE ({model_steps.to_duckdb_params(text)})", read="duckdb")
    except sqlglot.errors.SqlglotError as exc:
        raise ModelError(f"{what} cannot be turned into Spark SQL: {str(exc).splitlines()[0]}") from exc
    cond = tree.args["where"].this
    while isinstance(cond, exp.Paren):
        cond = cond.this
    return cond.sql(dialect="spark")


def _compile_steps(con, spec: ModelSpec, params: dict[str, Any]) -> dict[str, Any]:
    """Compile the steps one by one; each step's columns come from DuckDB (LIMIT 0) over what it reads."""
    duckdb = _duckdb()
    used = model_steps.used_steps(spec)
    compiled: dict[str, str] = {}
    cols: dict[str, list[str]] = {}

    def columns_of(name: str) -> list[str]:
        if name in cols:
            return cols[name]
        try:
            return list(con.sql(f"SELECT * FROM {_q(name)} LIMIT 0").columns)
        except duckdb.Error as exc:
            raise ModelError(f"unknown input or step {name!r}") from exc

    for st in spec.build.steps:
        if st.name not in used:
            continue
        try:
            compiled[st.name] = model_steps.compile_step(st, columns_of)
        except model_steps.StepError as exc:
            raise ModelError(str(exc)) from exc
        sql = model_steps.chain_sql(compiled, st.name)
        try:
            model_steps.check_params(spec, sql)
            check_select(model_steps.to_duckdb_params(sql))
            duck, bound = model_steps.bind(sql + " LIMIT 0", params)
            cols[st.name] = list(con.sql(duck, params=bound or None).columns)
        except model_steps.StepError as exc:
            raise ModelError(f"step {st.name}: {exc}") from exc
        except (duckdb.Error, ModelError) as exc:
            raise ModelError(f"step {st.name} ({st.type}) does not build: {_clean(exc)}") from exc
    unused = [st.name for st in spec.build.steps if st.name not in used]
    return {"sql": model_steps.chain_sql(compiled, spec.build.output or ""), "compiled": compiled,
            "columns": cols, "unused": unused}


def _step_stats(con, spec: ModelSpec, plan: dict[str, Any], params: dict[str, Any], limit: int
                ) -> list[dict[str, Any]]:
    """Rows, a sample and join checks for every step (preview per step, D94)."""
    duckdb = _duckdb()
    by_name = {st.name: st for st in spec.build.steps}
    compiled = plan["compiled"]
    suggest = model_steps.keep_suggestions(spec)
    out = []

    def count(sql: str) -> int:
        duck, bound = model_steps.bind(sql, params)
        return con.execute(duck, bound or None).fetchall()[0][0]

    for name in compiled:
        st = by_name[name]
        chain = model_steps.chain_sql(compiled, name)
        item: dict[str, Any] = {"name": name, "type": st.type, "columns": plan["columns"].get(name, []),
                                "warnings": [], "compute": st.compute, "checkpoint": st.checkpoint,
                                "keep": st.kept(), "suggestions": suggest.get(name, [])}
        try:
            item["rows"] = count(f"SELECT count(*) FROM ({chain}) AS __c")
            duck, bound = model_steps.bind(chain + f" LIMIT {int(limit)}", params)
            item["sample"] = _rows(_utc(_as_table(con.sql(duck, params=bound or None).to_arrow_table())))
            if st.type == "join":
                item["warnings"] = _step_join_warnings(con, compiled, st, params, count)
        except (duckdb.Error, ModelError) as exc:
            item.update(rows=None, sample=[], error=_clean(exc))
        out.append(item)
    for name in plan["unused"]:
        st = by_name[name]
        out.append({"name": name, "type": st.type, "columns": [], "rows": None, "sample": [], "unused": True,
                    "warnings": [{"kind": "unused", "message": f"{name} is not used by the output step."}]})
    return out


def _step_join_warnings(con, compiled: dict[str, str], st: Any, params: dict[str, Any], count) -> list[dict]:
    """Unmatched and fan-out rows per join of a join step, as the visual mapping reports them (D51)."""
    out = []
    # earlier steps as CTEs, so the join's inputs resolve; the step itself is left out
    names = list(compiled)
    prior = {n: compiled[n] for n in names[: names.index(st.name)]}
    with_ = ("WITH " + ",\n".join(f"{n} AS ({sql})" for n, sql in prior.items()) + "\n") if prior else ""
    frm = f"FROM {st.primary}"
    before = count(f"{with_}SELECT count(*) {frm}")
    for j in st.joins:
        cond = model_steps.join_condition(j)
        unmatched = count(f"{with_}SELECT count(*) {frm} LEFT JOIN (SELECT *, 1 AS __m FROM {j.input}) AS {j.input} "
                          f"ON {cond} WHERE {j.input}.__m IS NULL")
        frm += f" {'LEFT JOIN' if j.how == 'left' else 'JOIN'} {j.input} ON {cond}"
        after = count(f"{with_}SELECT count(*) {frm}")
        if unmatched:
            what = "kept with empty columns" if j.how == "left" else "dropped"
            out.append({"kind": "unmatched", "input": j.input,
                        "message": f"{unmatched} of {before} rows find no match in {j.input} ({what})."})
        expected = before if j.how == "left" else before - unmatched
        if after > expected:
            out.append({"kind": "fan_out", "input": j.input,
                        "message": f"Joining {j.input} multiplies rows: {before} before, {after} after. "
                                   "Its join keys are not unique."})
        before = after
    return out


# DuckDB ------------------------------------------------------------------------------------------

def _duckdb():
    try:
        import duckdb
    except ImportError as exc:  # pragma: no cover - duckdb is a core dependency
        raise ModelError("DuckDB is not installed; run: pip install -e .") from exc
    return duckdb


def check_select(sql: str) -> None:
    """One SELECT (or WITH ... SELECT) statement, checked by DuckDB's own parser."""
    duckdb = _duckdb()
    if not sql.strip():
        raise ModelError("the model has no SQL")
    try:
        statements = duckdb.extract_statements(sql)
    except duckdb.Error as exc:
        raise ModelError(f"SQL does not parse: {_clean(exc)}") from exc
    if len(statements) != 1:
        raise ModelError("the model SQL must be exactly one statement")
    if statements[0].type != duckdb.StatementType.SELECT:
        raise ModelError("the model SQL must be a SELECT (no DDL, DML or settings)")


def _clean(exc: BaseException) -> str:
    text = str(exc).strip()
    text = re.sub(r"^\w+ Error: ", "", text)
    return text.split("\n\nLINE")[0].replace("\n", " ")


def _connect():
    """DuckDB starts in the machine's time zone and returns timestamps in it; Iceberg stores UTC only."""
    duckdb = _duckdb()
    con = duckdb.connect(":memory:")
    con.execute("SET TimeZone = 'UTC'")
    surrogate_keys.add_function(con)
    return con


def _utc(table: pa.Table) -> pa.Table:
    """Cast every timestamp-with-zone column to UTC (the same instants), whatever zone it came back in."""
    fields = []
    for f in table.schema:
        if pa.types.is_timestamp(f.type) and f.type.tz and f.type.tz != "UTC":
            f = f.with_type(pa.timestamp(f.type.unit, tz="UTC"))
        fields.append(f)
    schema = pa.schema(fields)
    return table if schema == table.schema else table.cast(schema)


def _lock(con) -> None:
    """No files, no network, no changing that back: the SQL sees only the registered inputs."""
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


# Build, preview, tests ---------------------------------------------------------------------------

def is_spark(engine) -> bool:
    return getattr(engine, "name", "") == "spark_iceberg"


def spark_sql(sql: str) -> str:
    """Model SQL is written for DuckDB; Spark SQL gets it through sqlglot (D66)."""
    import sqlglot

    try:
        return surrogate_keys.for_spark(sqlglot.parse_one(sql, read="duckdb")).sql(dialect="spark", pretty=True)
    except sqlglot.errors.ParseError as exc:
        raise ModelError(f"SQL cannot be converted to Spark SQL: {exc}") from exc


def _spark_inputs(settings: Settings, engine, spec: ModelSpec, depth: int, params: dict[str, Any] | None = None,
                  rebuild: changed_rows.Rebuild | None = None) -> tuple[dict[str, Any], list[dict]]:
    """Each input as a Spark DataFrame, read the way the local engine reads it (D128): an object's rows in the
    Spark datalake (current versions, or every version for `read: history`); before Spark has loaded the object,
    its rows in the local datalake; before either has, its synthetic sample with the same audit columns. A model
    input is its Spark table, else the model built on Spark. An input's `filter` applies on Spark too. With `rebuild`,
    the caller counts the rows it keeps, and a model input is read as of the save that the run notes (D192, D196)."""
    count = rebuild is None
    views: dict[str, Any] = {}
    info = []
    for inp in spec.inputs:
        if inp.kind == "object":
            whole = catalog.load_table_spec(settings, spec.domain, inp.ref)
            ospec = whole.in_datalake()
            history = inp.read == "history"
            source = "spark datalake history" if history else "spark datalake"
            if inp.read == "live" and (parts := _with_waiting(settings, engine, whole)):
                df, source = engine.frame_of(spark_sql(parts[2]), {"__lake": parts[0], "__waiting": parts[1]}), f"spark {LIVE_SOURCE}"
            else:
                df = engine.history_frame(ospec) if history else engine.current_state(ospec)
            if df is not None:
                df = df.drop(*left_out(whole))
            if df is not None:
                missing = not_loaded_columns(ospec, df.columns)
                if missing:  # a newer file was loaded only locally, or not yet (D158)
                    types = {c.name: arrow_type(c.type) for c in ospec.columns}
                    df = engine.with_null_columns(df, {n: types[n] for n in missing},
                                                  [c.name for c in ospec.columns])
            else:
                local, missing = _local_datalake_rows(settings, whole, inp.read)
                if local is not None:
                    df = engine.frame_from_arrow(local)
                    source = "local datalake (not loaded on Spark yet)"
                else:
                    df, source = engine.frame_from_arrow(sample_input(settings, ospec)), SAMPLE_SOURCE
        else:
            missing = []
            mspec = _behind_spec(settings, engine, spec.domain, inp.ref)
            if depth >= MAX_DEPTH:
                raise ModelError(f"models nest more than {MAX_DEPTH} deep (is there a cycle through {inp.ref}?)")
            history = inp.read == "history"
            df = engine.table_frame(mspec.layer, mspec.model, rebuild.reads(inp.alias) if rebuild is not None else None,
                                    versions=history) if not engine.from_inputs or history else None  # see _raw_input
            source = f"spark {mspec.layer} table" + (", every version" if history else "")
            if df is None:
                inner = _build_behind(settings, engine, mspec, depth)
                rows_ = _versions(settings, spec.domain, inp.ref, inner["output"]) if history else inner["output"]
                df, source = engine.frame_from_arrow(rows_), _computed_source(inner["inputs"])
            elif history:
                said = engine.table_says(mspec.layer, mspec.model, model_history.KEYS) if rebuild is None else None  # of the table now
                df = surrogate_keys.filled_in_spark(settings, surrogate_keys.published_first(settings, spec.domain, inp.ref), df, said)
        if inp.filter and inp.filter.strip():
            df, rows = _spark_filter(engine, inp, df, params or {}, model_steps.param_types(spec), count)
        else:
            rows = df.count() if count else None
        views[inp.alias] = df
        if count:
            log(f"Input {inp.alias} ({inp.ref}): {rows} rows from the {source}")
        info.append({"alias": inp.alias, "ref": inp.ref, "kind": inp.kind, "rows": rows, "source": source,
                     "columns": df.columns, "read": inp.read, "missing_columns": missing})
    return views, info


def _local_datalake_rows(settings: Settings, spec: ObjectSpec, read: str) -> tuple[pa.Table | None, list[str]]:
    """An object's rows in the local datalake, read as a model input, and the spec columns it does not have yet;
    (None, []) when it has none."""
    local = catalog.make_engine(settings, "local")
    con = _connect()
    try:
        return _object_rows(con, spec, local.load_arrow("datalake", spec.table_name), read, settings)
    finally:
        con.close()
        close = getattr(local, "close", None)
        if close:
            close()


def bound_spark_sql(types: dict[str, str], text: str, params: dict[str, Any]) -> str:
    """Spark SQL with each `:name` written in as a typed literal (D155): the way LUMEN binds the compiled SQL.
    Spark with Iceberg's SQL extensions does not bind named arguments."""
    try:
        return model_steps.bind_spark(text, model_steps.spark_markers(text), params, types)
    except model_steps.StepError as exc:
        raise ModelError(str(exc)) from exc


def _spark_filter(engine, inp: ModelInput, df, params: dict[str, Any], types: dict[str, str], count: bool = True):
    """An input's filter, written for DuckDB like the model SQL, run in Spark SQL with its parameters bound: the rows
    it leaves, and how many. Spark runs it only when the rows are counted, so an error in a value shows then."""
    sql = f"SELECT * FROM __flt WHERE ({inp.filter})"
    try:
        df = engine.filter_frame(df, bound_spark_sql(types, spark_sql(model_steps.to_duckdb_params(sql)), params))
        return df, df.count() if count else None
    except ModelError:
        raise
    except Exception as exc:  # noqa: BLE001 - Spark analysis errors come back as the input's error
        raise ModelError(f"input {inp.alias}: filter does not run in Spark SQL: {_clean(exc).splitlines()[0]}") from exc


def _start_build(spec: ModelSpec, params: dict[str, Any] | None, business_date: date | None = None) -> tuple[dict[str, Any], str]:
    """The parameter values, and the model's SQL after its checks ("" for a model in steps, compiled later)."""
    try:
        if params is None:  # a model behind another one
            params = model_steps.resolve_params(spec, business_date=business_date)
        if spec.build.mode == "steps":
            return params, ""
        _check_mapping(spec)
        sql = model_sql(spec)
        model_steps.check_params(spec, sql)
    except model_steps.StepError as exc:
        raise ModelError(str(exc)) from exc
    check_select(model_steps.to_duckdb_params(sql))
    return params, sql


def _check_mapping(spec: ModelSpec) -> None:
    """Stop a visual mapping that cannot build, with words a person can act on (D223)."""
    problem = mapping_problem(spec.build.mapping) if spec.build.mode == "mapping" and spec.build.mapping else None
    if problem:
        raise ModelError(problem)


@contextmanager
def _spark_result(engine, spec: ModelSpec, views: dict[str, Any], params: dict[str, Any], sql: str,
                  steps: list[dict[str, Any]] | None = None) -> Iterator[tuple[Any, dict[str, Any] | None, str]]:
    """The model over its Spark inputs: its rows as a DataFrame that can be used until the block ends, its compiled
    steps, and the SQL Spark runs. With `steps`, the rows of each step are counted in Spark and added to it."""
    types = model_steps.param_types(spec)
    if spec.build.mode != "steps":
        engine_sql = spark_sql(model_steps.to_duckdb_params(sql))
        log(f"Running the model SQL in Spark SQL:\n{engine_sql}")
        with _spark_errors(), engine.sql_frame(bound_spark_sql(types, engine_sql, params), views) as df:
            yield df, None, engine_sql
        return
    con = _connect()
    try:  # plan the steps over empty inputs with Spark's columns
        for alias, df in views.items():
            con.register(alias, _utc(engine.to_arrow(df.limit(0))))
        plan = _compile_steps(con, spec, params)
    finally:
        con.close()
    stages = spark_stages(spec, plan["compiled"], list(plan["compiled"]))  # as LUMEN runs them (D156)
    engine_sql = "\n\n".join(f"-- stage {st['name']} (keep: {st['keep']})\n{st['sql']}" for st in stages)
    log(f"Running the model in {len(stages)} Spark SQL stage(s):\n{engine_sql}")
    for stage in stages:
        stage["sql"] = bound_spark_sql(types, stage["sql"], params)
    kinds = {st.name: st.type for st in spec.build.steps}

    def count_steps(stage: dict[str, Any]) -> None:
        for i, name in enumerate(stage["steps"]):
            if name == stage["name"]:  # the stage itself, so rows that are kept are worked out once
                rows = engine.spark.table(name).count()
            else:
                text = without_ctes(spark_sql(model_steps.to_duckdb_params(
                    model_steps.chain_sql(plan["compiled"], name, only=stage["steps"][:i + 1]))))
                rows = engine.spark.sql(bound_spark_sql(types, text, params)).count()
            steps.append({"name": name, "type": kinds[name], "rows": rows})
            log(f"Step {name} ({kinds[name]}): {rows} rows")

    with _spark_errors(), engine.stage_frame(stages, views, spec.model,
                                             ready=count_steps if steps is not None else None) as df:
        yield df, plan, engine_sql


@contextmanager
def _spark_errors() -> Iterator[None]:
    """Spark's own errors come back as the model's error. The engine and the checks raise ModelError themselves."""
    from py4j.protocol import Py4JError
    from pyspark.errors import PySparkException

    try:
        yield
    except (PySparkException, Py4JError) as exc:
        raise ModelError(f"Spark SQL failed: {_clean(exc).splitlines()[0]}") from exc


def _check_columns(settings: Settings, spec: ModelSpec, types: dict[str, str]) -> None:
    columns = list(types)
    missing = [k for k in spec.key if k not in columns]
    if missing:
        raise ModelError(f"key columns {missing} are not in the output (columns: {columns})")
    taken = [c for c in columns if c.lower() in MODEL_COLUMNS]
    if taken:
        raise ModelError(f"PRISM adds the column{'s' if len(taken) > 1 else ''} {', '.join(taken)} to every model table. "
                         "Give this output column another name, or leave it out")
    if why := surrogate_keys.key_problem(spec, types):
        raise ModelError(why)
    try:
        model_history.check_columns(settings, spec, types)
    except model_history.HistoryError as exc:
        raise ModelError(str(exc)) from exc


def _blank_columns(info: list[dict[str, Any]], engine: str) -> list[dict[str, Any]]:
    warnings = [missing_columns_warning(i, engine) for i in info if i.get("missing_columns")]
    for w in warnings:
        log(w["message"], "warn")
    return warnings


def _log_tests(tests: list[dict[str, Any]]) -> None:
    for t in tests:
        log(f"Test {t['name']}: {t['status']}: {t['message']}",
            "error" if t["status"] in ("failed", "error") else "warn" if t["status"] == "warned" else "info")


def _build(settings: Settings, engine, spec: ModelSpec, depth: int = 0, params: dict[str, Any] | None = None,
           step_limit: int | None = None, rebuild: changed_rows.Rebuild | None = None,
           ops: "_LocalOps | None" = None) -> dict[str, Any]:
    """Run the model SQL over its inputs; returns output and inputs (Arrow) plus join warnings. On the Spark
    engine the SQL and the tests run in Spark SQL over the Spark tables; join checks then run on the result.
    A multi-step model compiles its steps over the inputs first (D115); step_limit adds a preview per step.
    `rebuild` (local engine) keeps only the rows this run builds (D192)."""
    duckdb = _duckdb()
    _check_keys(settings, spec)
    _check_mapping(spec)
    written, (spec, live, repeats) = spec, live_model.expand(settings, spec)
    steps_mode = spec.build.mode == "steps"
    params, sql = _start_build(spec, params, engine.as_of.date() if engine.as_of is not None else None)
    con = _connect()
    plan: dict[str, Any] | None = None
    try:
        inputs: dict[str, pa.Table] = {}
        info = []
        engine_sql = None
        if is_spark(engine):
            views, info = _spark_inputs(settings, engine, spec, depth, params)
            with _spark_result(engine, spec, views, params, sql) as (df, plan, engine_sql):
                output = _utc(engine.to_arrow(df))
            log(f"Spark SQL returned {output.num_rows} rows")
            for i in info:
                inputs[i["alias"]] = _utc(engine.to_arrow(views[i["alias"]]))
        else:
            for inp in spec.inputs:
                table, source, missing = _input_table(settings, engine, con, spec.domain, inp, depth, params,
                                                      rebuild.reads(inp.alias) if rebuild is not None else None)
                inputs[inp.alias] = table
                info.append({"alias": inp.alias, "ref": inp.ref, "kind": inp.kind, "rows": table.num_rows,
                             "source": source, "columns": table.schema.names, "read": inp.read,
                             "missing_columns": missing})
        if rebuild is not None:
            inputs = dict(rebuild.narrow(inputs, ops, lambda t: t.schema.names))
            for i in info:
                i["rows"] = inputs[i["alias"]].num_rows
        for alias, table in inputs.items():
            con.register(alias, table)
        _lock(con)
        if steps_mode and plan is None:
            plan = _compile_steps(con, spec, params)
        if plan is not None:
            sql = plan["sql"]
        if not is_spark(engine):
            duck, bound = model_steps.bind(sql, params)
            try:
                output = _utc(_as_table(con.sql(duck, params=bound or None).to_arrow_table()))
            except duckdb.Error as exc:
                raise ModelError(f"SQL failed: {_clean(exc)}") from exc
            if rebuild is not None:
                output = rebuild.pick(output, ops)
        _check_columns(settings, written, dict(_types_of(output)))
        warnings = _blank_columns(info, "spark" if is_spark(engine) else "local")
        warnings += _join_warnings(con, written, live, params) if written.build.mode == "mapping" else []
        steps = []
        if plan is not None:
            steps = _step_stats(con, spec, plan, params, step_limit if step_limit is not None else 0)
            for st in steps:
                warnings += [{**w, "step": st["name"]} for w in st["warnings"]]
                log(f"Step {st['name']} ({st['type']}): {st['rows'] if st['rows'] is not None else '?'} rows")
        if is_spark(engine):  # the rules in Spark SQL, as a run and LUMEN check them
            engine.frame_from_arrow(output).createOrReplaceTempView("__out")
            tests = _tests(_SparkQueries(engine), spec, output.num_rows, info)
            tests += _key_tests(settings, engine, written, _SparkQueries(engine)) if depth == 0 else []
        else:
            con.register("__out", output)
            tests = _tests(con, spec, output.num_rows, info, rebuild)
            tests += _key_tests(settings, engine, written, con) if depth == 0 else []
        tests += live_model.key_tests(repeats, _typed(spec, params), lambda text: con.execute(text).fetchall()[0][0])
    finally:
        con.close()
    if depth == 0:
        tests += [run_example(settings, written, ex) for ex in spec.tests.examples]
    _log_tests(tests)
    return {"sql": sql, "engine_sql": engine_sql, "output": output, "inputs": info, "warnings": warnings,
            "input_tables": inputs, "tests": tests, "steps": steps, "rows": output.num_rows,
            "params": {k: catalog._json_value(v) for k, v in params.items()}}


class _SparkQueries:
    """The two DuckDB calls the tests use, answered by Spark, so a test is written once for both engines."""

    def __init__(self, engine):
        self.engine = engine

    def sql(self, text: str) -> "_SparkQueries":
        with _spark_errors():
            self.table = _utc(self.engine.to_arrow(self.engine.spark.sql(spark_sql(text))))
        return self

    execute = sql

    def to_arrow_table(self) -> pa.Table:
        return self.table

    def fetchall(self) -> list[tuple]:
        return [tuple(r.values()) for r in self.table.to_pylist()]


def _typed(spec: ModelSpec, params: dict[str, Any]) -> dict[str, tuple[str, Any]]:
    types = model_steps.param_types(spec)
    return {name: (types[name], value) for name, value in params.items() if name in types}


def _count_in_spark(engine, text: str, views: dict[str, Any]) -> int:
    with _spark_errors(), engine.sql_frame(spark_sql(text), views) as df:
        return df.first()[0]


@contextmanager
def _build_in_spark(settings: Settings, engine, spec: ModelSpec, params: dict[str, Any],
                    rebuild: changed_rows.Rebuild | None = None) -> Iterator[dict[str, Any]]:
    """The model's rows, with their hashes, kept in Spark until the block ends (D191), with what a run records:
    inputs, steps and tests. No input and no result is brought into Python, so a large table does not have to fit
    there. Join warnings and step samples are for Verify, and are not worked out here. `rebuild` keeps only the rows
    this run builds (D192)."""
    _check_keys(settings, spec)
    _check_mapping(spec)
    written, (spec, _, repeats) = spec, live_model.expand(settings, spec)
    params, sql = _start_build(spec, params)
    views, info = _spark_inputs(settings, engine, spec, 0, params, rebuild)
    steps: list[dict[str, Any]] = []
    with ExitStack() as after:
        ops = _SparkOps(settings, engine, spec)
        if rebuild is not None:
            with _spark_errors():
                views = rebuild.narrow(views, ops, lambda df: df.columns)
                for i in info:
                    i["rows"] = ops.count(views[i["alias"]])
                    log(f"Input {i['alias']} ({i['ref']}): {i['rows']} rows from the {i['source']}")
        df, _, _ = after.enter_context(_spark_result(engine, spec, views, params, sql, steps))
        _check_columns(settings, written, dict(df.dtypes))
        if rebuild is not None:
            df = rebuild.pick(df, ops)
        _blank_columns(info, "spark")
        with engine.staged(engine.with_hashes(df, spec.key), spec.model) as frame:
            rows = frame.count()
            log(f"Spark SQL returned {rows} rows")
            frame.drop("key_hash", "record_hash").createOrReplaceTempView("__out")
            try:
                tests = _tests(_SparkQueries(engine), spec, rows, info, rebuild)
                tests += _key_tests(settings, engine, written, _SparkQueries(engine))
                tests += live_model.key_tests(repeats, _typed(spec, params), lambda text: _count_in_spark(engine, text, views))
            finally:
                engine.spark.catalog.dropTempView("__out")
            tests += [run_example(settings, written, ex) for ex in spec.tests.examples]
            _log_tests(tests)
            yield {"frame": frame, "rows": rows, "inputs": info, "tests": tests, "steps": steps, "ops": ops}


def _filters_on(m: Mapping, known: set[str]) -> list[str]:
    """The filters of the mapping that read only these inputs. A filter that names no input before a column, or has a
    query of its own, cannot be placed before the last join, so it is left out."""
    import sqlglot
    from sqlglot import exp

    placed = []
    for text in m.filters:
        try:
            tree = sqlglot.parse_one(f"SELECT 1 WHERE ({model_steps.to_duckdb_params(text)})", read="duckdb")
        except Exception:  # noqa: BLE001 - the build itself reports a filter that cannot be read
            continue
        if len(list(tree.find_all(exp.Select))) == 1 and all(c.table in known for c in tree.find_all(exp.Column)):
            placed.append(f"({text})")
    return placed


def _join_warnings(con, spec: ModelSpec, live: str = "", params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Rows without a match, and rows that a join multiplies. `live`: the WITH part that gives the live inputs (D211).
    The "no match" note counts the rows that pass the filters of the mapping, as far as a filter reads only the inputs
    joined by then: a row that a filter takes out is not in the table, so it is not counted as one with no match (D228)."""
    m = spec.build.mapping
    assert m is not None
    out = []
    frm = f"FROM {m.primary}"
    known = {m.primary}

    def count(sql: str) -> int:
        duck, bound = model_steps.bind(f"{live}\n{sql}", params or {})
        return con.execute(duck, bound or None).fetchall()[0][0]

    before = count(f"SELECT count(*) {frm}")
    for j in m.joins:
        cond = j.condition()
        marked = f"{frm} LEFT JOIN (SELECT *, 1 AS __m FROM {j.input}) AS {j.input} ON {cond} WHERE {j.input}.__m IS NULL"
        unmatched = count(f"SELECT count(*) {marked}")
        earlier = _filters_on(m, known)
        known.add(j.input)
        passing = _filters_on(m, known)
        shown, of = unmatched, before
        if unmatched and passing:
            shown = count(f"SELECT count(*) {marked} AND {' AND '.join(passing)}")
            of = count(f"SELECT count(*) {frm} WHERE {' AND '.join(earlier)}") if earlier else before
        frm += f" {'LEFT JOIN' if j.how == 'left' else 'JOIN'} {j.input} ON {cond}"
        after = count(f"SELECT count(*) {frm}")
        if shown:
            what = "kept with empty columns" if j.how == "left" else "dropped"
            out.append({"kind": "unmatched", "input": j.input,
                        "message": f"{shown} of {of} rows find no match in {j.input} ({what})."})
        expected = before if j.how == "left" else before - unmatched
        if after > expected:
            out.append({"kind": "fan_out", "input": j.input,
                        "message": f"Joining {j.input} multiplies rows: {before} before, {after} after. "
                                   "Its join keys are not unique."})
        before = after
    return out


def _rows(table: pa.Table) -> list[dict[str, Any]]:
    return [{k: catalog._json_value(v) for k, v in r.items()} for r in table.to_pylist()]


def _out_columns(con) -> list[str]:
    return _as_table(con.sql("SELECT * FROM __out LIMIT 0").to_arrow_table()).schema.names


def _tests(con, spec: ModelSpec, rows_out: int, inputs: list[dict[str, Any]],
           rebuild: changed_rows.Rebuild | None = None) -> list[dict[str, Any]]:
    duckdb = _duckdb()
    results = []
    key = ", ".join(_q(k) for k in spec.key)
    if "key_unique" in spec.tests.generated:
        dupes = con.sql(f"SELECT {key}, count(*) AS rows FROM __out GROUP BY {key} HAVING count(*) > 1").to_arrow_table()
        dupes = _as_table(dupes)
        results.append({"name": "key_unique", "kind": "generated", "status": "failed" if dupes.num_rows else "passed",
                        "failed_rows": dupes.num_rows, "samples": _rows(dupes.slice(0, FAIL_SAMPLES)),
                        "message": f"{dupes.num_rows} keys appear more than once" if dupes.num_rows else
                        f"key ({', '.join(spec.key)}) is unique"})
    if "key_not_null" in spec.tests.generated:
        cond = " AND ".join(f"{_q(k)} IS NULL" for k in spec.key)
        n = con.execute(f"SELECT count(*) FROM __out WHERE {cond}").fetchall()[0][0]
        results.append({"name": "key_not_null", "kind": "generated", "status": "failed" if n else "passed",
                        "failed_rows": n, "samples": [],
                        "message": f"{n} rows have an empty key" if n else "every row has a key"})
    if "row_counts" in spec.tests.generated:
        counts = ", ".join(f"{i['alias']} {i['rows']}" for i in inputs)
        status = "passed" if rows_out or (rebuild is not None and not rebuild.all_rows) else "warned"
        results.append({"name": "row_counts", "kind": "generated", "status": status, "failed_rows": 0, "samples": [],
                        "message": f"output {rows_out} rows; inputs: {counts}"})
    for rule in spec.tests.business:
        bad = "failed" if rule.status == "active" else "warned"
        where = f"NOT coalesce(({rule.rule}), TRUE)"
        try:
            check_select(f"SELECT * FROM __out WHERE {where}")
            n = con.execute(f"SELECT count(*) FROM __out WHERE {where}").fetchall()[0][0]
            samples = _as_table(con.sql(f"SELECT * FROM __out WHERE {where} LIMIT {FAIL_SAMPLES}").to_arrow_table())
        except (duckdb.Error, ModelError) as exc:
            # A rule written for an earlier build can name columns this one does not have (D201).
            gone = grounding.missing_columns(rule.rule, _out_columns(con))
            results.append({"name": rule.name, "kind": "business", "status": "error", "failed_rows": 0, "samples": [],
                            "rule": rule.rule, **({"missing_columns": gone} if gone else {}),
                            "message": f"the table has no column {', '.join(gone)}" if gone else
                            f"rule does not run: {_clean(exc)}"})
            continue
        results.append({"name": rule.name, "kind": "business", "status": bad if n else "passed", "failed_rows": n,
                        "rule": rule.rule, "samples": _rows(samples),
                        "message": f"{n} rows break the rule" if n else "every row meets the rule"})
    return results


def _key_tests(settings: Settings, engine, spec: ModelSpec, con: Any) -> list[dict[str, Any]]:
    """The checks of the code lists (D218), and of the surrogate key and the links (D216) with the tables they belong to. All of
    them read the rows of the run in `__out`."""
    codes = code_lists.tests(spec, lambda text: con.execute(text).fetchall())
    if not spec.surrogate_key and not spec.links:
        return codes
    names: list[str] = []

    def table(name: str, of: ModelSpec, versions: bool, other: bool = True) -> dict[str, str]:
        """Another model's table gets the numbers that it does not have yet, as in the input of the link."""
        names.append(name)
        said = engine.table_says(of.layer, of.model, model_history.KEYS)
        if is_spark(engine):
            df = engine.table_frame(of.layer, of.model, versions=versions)
            if df is None:
                return {}
            df = surrogate_keys.filled_in_spark(settings, of, df, said, versions) if other else df
            df.createOrReplaceTempView(name)
            return dict(df.dtypes)
        rows = engine.load_arrow(of.layer, of.model, versions=versions)
        if rows is None:
            return {}
        if other:
            rows = surrogate_keys.filled(settings, of, model_history.as_versions(settings, rows) if versions else rows, said, versions)
        con.register(name, rows)
        return dict(_types_of(rows))

    try:
        own = table(surrogate_keys.OWN, spec, versions=spec.keeps_history, other=False) if spec.surrogate_key else {}
        others = {n: table(f"{surrogate_keys.OTHER}{n}", surrogate_keys.target(settings, spec.domain, link).spec, versions=bool(link.as_of))
                  for n, link in enumerate(spec.links)}
        return codes + surrogate_keys.tests(settings, spec, own, others, lambda text: con.execute(text).fetchall())
    finally:
        for name in names if is_spark(engine) else ():
            engine.spark.catalog.dropTempView(name)


def _same(expected: Any, actual: Any) -> bool:
    """An example's expected value against the output's: numbers compare as numbers, times by their ISO text."""
    if expected is None or actual is None:
        return expected is None and actual is None
    if isinstance(actual, bool) or isinstance(expected, bool):
        return str(expected).lower() == str(actual).lower()
    if isinstance(actual, (int, float, Decimal)):
        try:
            return Decimal(str(expected)) == Decimal(str(actual))
        except (InvalidOperation, ValueError):
            return False
    if isinstance(actual, (datetime, date)):
        text = actual.isoformat().replace("+00:00", "")
        want = str(expected).replace("Z", "").replace(" ", "T").replace("+00:00", "")
        return text == want or text.startswith(want) or text.rstrip("0").rstrip(".") == want.rstrip("0").rstrip(".")
    return str(expected) == str(actual)


def _beside(expect: list[dict[str, Any]], actual: list[dict[str, Any]], key: list[str]
            ) -> tuple[list[tuple[dict[str, Any], dict[str, Any] | None]], list[dict[str, Any]]]:
    """Each expected row with the output row that belongs to it, or None when no row is like it, and the output rows
    that are left (D203). A full match goes first, then equal key columns, then the most equal columns. When the
    expected row has the whole key, only a row with that key belongs to it. An output row is used once, so that two
    expected rows never point to the same one."""
    ranked = []
    for e, want in enumerate(expect):
        for a, row in enumerate(actual):
            equal = {k for k, v in want.items() if _same(v, row.get(k))}
            if equal and (equal.issuperset(key) or not set(want).issuperset(key)):
                ranked.append((len(equal) < len(want), -len(equal & set(key)), -len(equal), e, a))
    pair: dict[int, int] = {}
    used: set[int] = set()
    for *_, e, a in sorted(ranked):
        if e not in pair and a not in used:
            pair[e] = a
            used.add(a)
    e_left = [e for e in range(len(expect)) if e not in pair]
    a_left = [a for a in range(len(actual)) if a not in used]
    if len(e_left) == len(a_left) == 1:  # one on each side: they belong together, though no value is equal
        pair[e_left[0]] = a_left.pop()
    return [(want, actual[pair[e]] if e in pair else None) for e, want in enumerate(expect)], [actual[a] for a in a_left]


def _compared(expected: dict[str, Any] | None, row: dict[str, Any] | None) -> dict[str, Any]:
    """One expected row beside one output row, and the columns that differ. A person reads what is wrong instead of
    comparing two long rows (D173). None on one side: the row is extra, or missing."""
    closest = None if row is None else {k: catalog._json_value(v) for k, v in row.items()}
    both = (expected or {}) if row is not None else {}
    differs = [{"column": k, "expected": v, "actual": closest.get(k)} for k, v in both.items() if not _same(v, row.get(k))]
    return {"expected": expected, "closest": closest, "differs": differs, "same": len(both) - len(differs)}


def _rows_said(n: int, what: str, verb: str = "") -> str:
    return f"{n} {what}row{'s' if n != 1 else ''} {verb or ('is' if n == 1 else 'are')}"


def _said(value: Any) -> str:
    return "blank" if value is None else "empty text" if value == "" else str(value)


def _plain_example_error(text: str) -> str:
    m = re.search(r'Values list "([^"]+)" does not have a column named "([^"]+)"', text)
    if m:
        return f"the model reads column {m.group(2)} from input {m.group(1)}, and the example's rows for it do not have it"
    m = re.search(r'Referenced column "([^"]+)" not found', text)
    if m:
        return f"the model reads column {m.group(1)}, and the example's rows do not have it"
    return text


def _missing_inputs(settings: Settings, spec: ModelSpec, example: Any) -> list[str]:
    """The columns an example gives that its inputs do not have, as alias.column (D202)."""
    out = []
    for inp in spec.inputs:
        have = set(_input_schema(settings, spec.domain, inp).names)
        out += [f"{inp.alias}.{c}" for c in dict.fromkeys(c for r in example.inputs.get(inp.alias) or [] for c in r)
                if c not in have]
    return out


def run_example(settings: Settings, spec: ModelSpec, example: Any) -> dict[str, Any]:
    """Run the model SQL on DuckDB over the example's input rows only and compare the expected rows. Columns an
    input row leaves out are empty; a column the input does not have is an error that names it."""
    duckdb = _duckdb()
    base = {"name": example.name, "kind": "example", "covers": list(example.covers), "failed_rows": 0,
            "description": example.description, "written_by": getattr(example, "written_by", None),
            "read_by": getattr(example, "read_by", None), "request": getattr(example, "request", None)}
    unknown_aliases = sorted(set(example.inputs) - {i.alias for i in spec.inputs})
    if unknown_aliases:
        return {**base, "status": "error", "samples": [], "example_broken": True,
                "message": f"the example names inputs the model does not have: {', '.join(unknown_aliases)}"}
    con = _connect()
    try:
        for inp in spec.inputs:
            schema = _input_schema(settings, spec.domain, inp)
            rows = example.inputs.get(inp.alias) or []
            bad = sorted({c for r in rows for c in r} - set(schema.names))
            if bad:
                return {**base, "status": "error", "samples": [], "example_broken": True,
                        "missing_inputs": _missing_inputs(settings, spec, example),
                        "message": f"input {inp.alias} has no column {', '.join(bad)}"}
            table = f"__ex_{inp.alias}"
            con.register("__schema", schema.empty_table())
            con.execute(f"CREATE TEMP TABLE {_q(table)} AS SELECT * FROM __schema")
            con.unregister("__schema")
            for r in rows:
                if not r:
                    continue
                cols = list(r)
                con.execute(f"INSERT INTO {_q(table)} BY NAME SELECT " + ", ".join(f"? AS {_q(c)}" for c in cols),
                            [r[c] if r[c] is None or isinstance(r[c], (int, float, bool)) else str(r[c]) for c in cols])
            con.register(inp.alias, _as_table(con.sql(f"SELECT * FROM {_q(table)}").to_arrow_table()))
        _lock(con)
        params = model_steps.resolve_params(spec)
        spec = with_keys(settings, spec)
        sql = _compile_steps(con, spec, params)["sql"] if spec.build.mode == "steps" else model_sql(spec)
        duck, bound = model_steps.bind(sql, params)
        output = _as_table(con.sql(duck, params=bound or None).to_arrow_table())
    except (duckdb.Error, ModelError, model_steps.StepError, catalog.NotFound) as exc:
        return {**base, "status": "error", "samples": [], "example_broken": True,
                "message": f"the example cannot run: {_plain_example_error(_clean(exc))}"}
    finally:
        con.close()
    actual = output.to_pylist()
    # Samples are stored on requests and sent to the browser, so they hold JSON values (ISO strings for
    # timestamps, strings for decimals); the comparison keeps the raw values.
    shown = [{k: catalog._json_value(v) for k, v in r.items()} for r in actual[:FAIL_SAMPLES]]
    missing_cols = sorted({c for e in example.expect for c in e} - set(output.schema.names))
    if missing_cols:
        return {**base, "status": "failed", "samples": shown, "missing_columns": missing_cols,
                "message": f"the output has no column {', '.join(missing_cols)}"}
    unmatched = [e for e in example.expect if not any(all(_same(v, a.get(k)) for k, v in e.items()) for a in actual)]
    extra = example.match == "exact" and len(actual) != len(example.expect)
    if unmatched or extra:
        n = len(example.expect)
        exact = example.match == "exact"
        # Not "exactly these rows": an expected row that is met is done, and so is the output row that meets it.
        rows = actual if exact else [a for a in actual if not any(all(_same(v, a.get(k)) for k, v in e.items())
                                                                  for e in example.expect)]
        pairs, others = _beside(example.expect if exact else unmatched, rows, spec.key)
        beside = [_compared(e, a) for e, a in pairs]
        missing = [c for c in beside if c["closest"] is None]
        wrong = [c for c in beside if c["differs"]]
        too_many = [_compared(None, a) for a in others] if exact else []
        why = []
        if wrong:
            shown_cols = [f"{d['column']} (expected {_said(d['expected'])}, got {_said(d['actual'])})"
                          for c in wrong for d in c["differs"]]
            more = f" and {len(shown_cols) - 3} more" if len(shown_cols) > 3 else ""
            why.append(f"{_rows_said(len(wrong), 'expected ', 'has' if len(wrong) == 1 else 'have')} wrong values: "
                       f"{', '.join(shown_cols[:3])}{more}")
        if missing:
            first = missing[0]["expected"]
            named = ", ".join(f"{k} {_said(v)}" for k, v in list(first.items())[:3])
            why.append(f"{_rows_said(len(missing), 'expected ')} missing{': ' if len(missing) == 1 else ', such as '}{named}")
        if too_many:
            why.append(f"{_rows_said(len(too_many), '')} extra")
        if not actual:
            why.append("the model gave no rows")
        elif extra:
            why.append(f"the example expects exactly {n} row{'s' if n != 1 else ''}, and the model gave {len(actual)}")
        return {**base, "status": "failed", "failed_rows": len(wrong) + len(missing),
                "compare": [c for part in (wrong, missing, too_many) for c in part[:FAIL_SAMPLES]],
                "compare_rows": len(wrong) + len(missing) + len(too_many),
                "tested_columns": list(dict.fromkeys(k for e in example.expect for k in e)),
                "samples": [{"expected": e} for e in unmatched[:3]] + [{"actual": a} for a in shown[:3]],
                "message": "; ".join(why)}
    return {**base, "status": "passed", "samples": [],
            "message": f"{len(example.expect)} expected rows found in the output of {sum(len(v) for v in example.inputs.values())} input rows"}


STEP_SAMPLE_ROWS = 20


def preview(settings: Settings, domain: str, data: dict[str, Any], limit: int = PREVIEW_ROWS,
            engine: str | None = None, log_id: str | None = None, params: dict[str, Any] | None = None
            ) -> dict[str, Any]:
    """Validate and build without writing. Never raises for a bad model: errors come back in the result.
    engine: local (DuckDB, default) or spark (Spark SQL over the Spark tables, D66). params: test values for
    the model's parameters (business_date included); defaults otherwise."""
    from prism.core import run_log

    with run_log.capture(log_id):
        return _preview(settings, domain, data, limit, engine, params)


def _preview(settings: Settings, domain: str, data: dict[str, Any], limit: int, engine: str | None,
             values: dict[str, Any] | None = None) -> dict[str, Any]:
    catalog.load_domain(settings, domain)
    try:
        spec = ModelSpec.model_validate({**data, "domain": domain})
    except ValidationError as exc:
        return {"ok": False, "errors": validation_errors(exc), "error": None}
    sql = planned_sql(settings, spec) if spec.build.mode == "steps" else model_sql(spec)
    name = catalog.resolve_engine(settings, engine)
    log(f"Verify {spec.layer}.{spec.model} on the {name} engine")
    try:
        params = model_steps.resolve_params(spec, {k: v for k, v in (values or {}).items() if v not in ("", None)})
        if spec.load is not None and spec.load.rebuild == "changed":
            _plan_or_refuse(settings, spec, input_specs(settings, spec))
        with _model_session(settings, name) as eng:
            built = _build(settings, eng, spec, params=params, step_limit=STEP_SAMPLE_ROWS)
    except model_steps.StepError as exc:
        log(str(exc), "error")
        return {"ok": False, "errors": [], "error": str(exc), "sql": _display_sql(sql), "engine": name}
    except (ModelError, catalog.NotFound, catalog.EngineUnavailable) as exc:
        log(str(exc), "error")
        return {"ok": False, "errors": [], "error": str(exc), "sql": _display_sql(sql), "engine": name}
    out = built["output"]
    targets = [c.model_dump() for c in target_columns(settings, spec, out)]
    return {"ok": True, "errors": [], "error": None, "sql": _display_sql(built["sql"]), "inputs": built["inputs"],
            "columns": [{"name": f.name, "type": str(f.type)} for f in out.schema], "target_columns": targets,
            "rows": _rows(out.slice(0, limit)), "row_count": out.num_rows,
            "warnings": built["warnings"], "tests": built["tests"], "yaml": dump_model(spec), "engine": name,
            "engine_sql": built["engine_sql"], "steps": built["steps"], "params": built["params"]}


@contextmanager
def _model_session(settings: Settings, engine: str):
    """An engine session; on Spark, Spark stages and log lines go to the live log too."""
    with catalog.engine_session(settings, engine) as eng:
        monitor = getattr(eng, "monitor", None)
        with (monitor() if monitor else nullcontext()):
            yield eng


# Build only the changed rows (D192) ----------------------------------------------------------------

class _LocalOps:
    """changed_rows.Ops with DuckDB over Arrow tables."""

    def __init__(self, settings: Settings, engine, spec: ModelSpec, params: dict[str, Any] | None = None):
        self.settings, self.engine, self.spec, self.params = settings, engine, spec, params or {}

    def __enter__(self) -> "_LocalOps":
        self.con = _connect()
        _lock(self.con)
        return self

    def __exit__(self, *exc: Any) -> None:
        self.con.close()

    def run(self, sql: str, frames: Any) -> pa.Table:
        for name, table in frames.items():
            self.con.register(name, table)
        try:
            duck, bound = model_steps.bind(sql, self.params)
            return _utc(_as_table(self.con.sql(duck, params=bound or None).to_arrow_table()))
        except _duckdb().Error as exc:
            raise ModelError(f"SQL failed: {_clean(exc)}") from exc
        finally:
            for name in frames:
                self.con.unregister(name)

    def count(self, frame: pa.Table) -> int:
        return frame.num_rows

    def keep(self, frame: pa.Table) -> pa.Table:
        return frame

    def versions(self, alias: str, keys: pa.Table, columns: list[str], saves: tuple[int, int]) -> pa.Table:
        def listed(rows: pa.Table) -> pa.Table:
            return rows.filter(pc.is_in(rows["key_hash"], value_set=keys["key_hash"].combine_chunks()))

        whole = _input_spec(self.settings, self.spec, alias)
        if isinstance(whole, ModelSpec):
            tables = [self._model_rows(alias, whole, save) for save in saves]
            return _utc(pa.concat_tables([listed(t).select(columns) for t in tables]))
        rows = listed(self.engine.load_arrow("datalake", whole.table_name))
        return _utc(_with_spec_columns(rows, whole.in_datalake())[0]).select(columns)

    def _model_rows(self, alias: str, whole: ModelSpec, save: int) -> pa.Table:
        every = _reads_history(self.spec, alias)
        rows = self.engine.load_arrow(whole.layer, whole.model, save, versions=every)
        return _versions(self.settings, self.spec.domain, whole.model, rows) if every else rows

    def written(self) -> pa.Table | None:
        return self.engine.load_arrow(self.spec.layer, self.spec.model)


class _SparkOps:
    """changed_rows.Ops with Spark SQL."""

    def __init__(self, settings: Settings, engine, spec: ModelSpec):
        self.settings, self.engine, self.spec = settings, engine, spec
        self.kept: list[tuple[Any, int]] = []  # with the number of rows

    def run(self, sql: str, frames: Any) -> Any:
        return self.engine.query_frame(spark_sql(sql), dict(frames))

    def count(self, frame: Any) -> int:
        known = [n for df, n in self.kept if df is frame]
        return known[0] if known else frame.count()

    def keep(self, frame: Any) -> Any:
        self.kept.append(self.engine.rows_as_they_are(frame))
        return self.kept[-1][0]

    def versions(self, alias: str, keys: Any, columns: list[str], saves: tuple[int, int]) -> Any:
        whole = _input_spec(self.settings, self.spec, alias)
        if isinstance(whole, ModelSpec):
            every = _reads_history(self.spec, alias)
            rows = [self.engine.table_frame(whole.layer, whole.model, save, versions=every) for save in saves]
            if every:
                to = surrogate_keys.published_first(self.settings, self.spec.domain, whole.model)
                rows = [surrogate_keys.filled_in_spark(self.settings, to, df) for df in rows]
            was, now = (df.join(keys, "key_hash", "left_semi").select(*columns) for df in rows)
            return was.unionByName(now)
        ospec = whole.in_datalake()
        df = self.engine.history_frame(ospec).join(keys, "key_hash", "left_semi")
        types = {c.name: arrow_type(c.type) for c in ospec.columns}
        missing = not_loaded_columns(ospec, df.columns)
        return self.engine.with_null_columns(df, {n: types[n] for n in missing}, list(types)).select(*columns)

    def written(self) -> Any:
        df = self.engine.table_frame(self.spec.layer, self.spec.model)
        return None if df is None or "record_hash" not in df.columns else \
            df.select(*self.spec.key, "key_hash", "record_hash")


def _input_spec(settings: Settings, spec: ModelSpec, alias: str) -> ObjectSpec | ModelSpec:
    i = next(i for i in spec.inputs if i.alias == alias)
    return catalog.load_table_spec(settings, spec.domain, i.ref) if i.kind == "object" else \
        load_model(settings, spec.domain, i.ref)[0]


def _reads_history(spec: ModelSpec, alias: str) -> bool:
    return any(i.alias == alias and i.read == "history" for i in spec.inputs)


def input_specs(settings: Settings, spec: ModelSpec) -> dict[str, Any]:
    return {i.alias: _input_spec(settings, spec, i.alias) for i in spec.inputs}


def keeps_change_list(spec: ObjectSpec | ModelSpec) -> bool:
    """An object keeps one when its spec asks for it (D187), a model when it builds only its changed rows (D196)."""
    if isinstance(spec, ModelSpec):
        return spec.load is not None and spec.load.rebuild == "changed"
    return spec.datalake.change_list


@contextmanager
def _planning(settings: Settings, spec: ModelSpec, inputs: dict[str, Any]
              ) -> Iterator[tuple[str, sql_reach.Reach, Callable[[str], dict[str, str]]]]:
    """The model over empty inputs: its SQL, what a change in each input reaches, and the columns of a query."""
    con = _connect()
    try:
        params = model_steps.resolve_params(spec)
        for i in spec.inputs:
            con.register(i.alias, _input_schema(settings, spec.domain, i).empty_table())
        sql = _compile_steps(con, spec, params)["sql"] if spec.build.mode == "steps" else model_sql(spec)

        def types_of(text: str) -> dict[str, str]:
            try:
                duck, bound = model_steps.bind(text, params)
                found = con.sql(duck, params=bound or None)
            except (_duckdb().Error, model_steps.StepError) as exc:
                raise ModelError(_clean(exc)) from exc
            return dict(zip(found.columns, map(str, found.types)))

        filters = [i.filter for i in spec.inputs if i.filter and i.filter.strip()]
        reach = sql_reach.read(model_steps.to_duckdb_params(sql), {i.alias: types_of(f"SELECT * FROM {i.alias}")
                                                                   for i in spec.inputs},
                               {a: s.key for a, s in inputs.items()}, spec.key,
                               [i.alias for i in spec.inputs if i.read != "history"])
        if made := [c.column for c in spec.codes if c.column in spec.key]:
            reach.refused = reach.refused or f"{made[0]} is a key column, and it comes from a code list"
        for text in filters:
            reach.refused = reach.refused or sql_reach.not_repeatable(
                f"SELECT {model_steps.to_duckdb_params(text)}")
        yield sql, reach, types_of
    except model_steps.StepError as exc:
        raise ModelError(str(exc)) from exc
    finally:
        con.close()


def changed_rows_plan(settings: Settings, spec: ModelSpec, inputs: dict[str, Any] | None = None) -> changed_rows.Plan:
    """What PRISM works out from the spec for `rebuild: changed`. Raises CannotRebuild when the model does not allow it."""
    with _planning(settings, spec, inputs or input_specs(settings, spec)) as (sql, reach, types_of):
        used = {*model_steps.params_used(sql), *(p for i in spec.inputs for p in model_steps.params_used(i.filter or ""))}
        return changed_rows.make(spec, sql, reach, types_of, sorted(used))


def _plan_or_refuse(settings: Settings, spec: ModelSpec, inputs: dict[str, Any]) -> changed_rows.Plan:
    try:
        return changed_rows_plan(settings, spec, inputs)
    except changed_rows.CannotRebuild as exc:
        raise ModelError(f"This model cannot build only its changed rows. {exc}") from exc


def changed_rows_options(settings: Settings, domain: str, data: dict[str, Any]) -> dict[str, Any]:
    """For the model form: whether this model, saved or not, can build only its changed rows, and for each input what
    PRISM proposes as the rows that a change there touches."""
    bare = {**data, "domain": domain, "load": None,
            "inputs": [{k: v for k, v in i.items() if k not in ("touches", "on_change")} for i in data.get("inputs") or []]}
    try:
        spec = ModelSpec.model_validate(bare)
    except ValidationError as exc:
        raise ModelError("; ".join(e["message"] for e in validation_errors(exc))) from exc
    inputs = input_specs(settings, spec)
    if reads_live(spec):
        return {"possible": False, "reason": "A mart that reads an input live builds all its rows in each run.",
                "full_every": FULL_EVERY, "limit": changed_rows.limit(settings), "inputs": []}
    with _planning(settings, spec, inputs) as (_, reach, _):
        uses = {i.alias: reach.uses.get(i.alias) or sql_reach.Use() for i in spec.inputs}  # none when it is refused
        return {"possible": reach.refused is None, "reason": reach.refused,
                "full_every": FULL_EVERY, "limit": changed_rows.limit(settings),
                "inputs": [{"alias": i.alias, "ref": i.ref, "kind": i.kind, "touches": uses[i.alias].touches,
                            "read_in_full": uses[i.alias].why_full or None,
                            "change_list": keeps_change_list(inputs[i.alias])}
                           for i in spec.inputs]}


def with_changed_rows(settings: Settings, domain: str, data: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """The model set to build only its changed rows, with PRISM's proposals filled in. When its SQL does not allow it, the
    model as it was, and why."""
    try:
        found = changed_rows_options(settings, domain, data)
    except (ModelError, catalog.NotFound) as exc:
        return data, str(exc)
    if not found["possible"]:
        return data, found["reason"]
    touches = {i["alias"]: i["touches"] for i in found["inputs"]}
    load = data.get("load") or {"delete_missing": True}  # a model without a load block replaces the whole table
    return {**data, "load": {**load, "pattern": "merge", "rebuild": "changed"},
            "inputs": [{**i, **({"touches": touches[i["alias"]]} if touches.get(i["alias"]) else {})}
                       for i in data["inputs"]]}, None


def _rebuild(settings: Settings, engine, spec: ModelSpec, params: dict[str, Any], started: datetime,
             all_rows: bool) -> changed_rows.Rebuild:
    inputs = input_specs(settings, spec)
    plan = _plan_or_refuse(settings, spec, inputs)
    print_ = changed_rows.fingerprint(with_keys(settings, spec), inputs)
    tables = {i.alias: ("datalake", inputs[i.alias].table_name) if i.kind == "object" else
              (inputs[i.alias].layer, i.ref) for i in spec.inputs}
    return changed_rows.Rebuild(settings, engine, spec, plan, tables, print_, params, started, asked=all_rows,
                                checked=changed_check_passed(settings, spec, print_))


def changed_check_passed(settings: Settings, spec: ModelSpec, print_: str) -> bool:
    """Whether Check changed rows (changed_check.py) passed for exactly this text of the model and its inputs."""
    found = _read_check(settings, spec)
    return bool(found and found.get("passed") and found.get("fingerprint") == print_)


def may_build_changed(settings: Settings, spec: ModelSpec) -> bool:
    """Whether a run of this model may build only its changed rows: the check passed for it as it is now."""
    try:
        return changed_check_passed(settings, spec, changed_rows.fingerprint(with_keys(settings, spec), input_specs(settings, spec)))
    except ModelError:  # a link that points to nothing any more: the run says it
        return False


def changed_check_state(settings: Settings, spec: ModelSpec) -> dict[str, Any] | None:
    """The last result of Check changed rows, and whether it still holds: `current` is False after an edit."""
    found = _read_check(settings, spec)
    if not found:
        return None
    try:
        now = changed_rows.fingerprint(with_keys(settings, spec), input_specs(settings, spec))
    except (ModelError, catalog.NotFound):
        now = None
    return {**found, "current": found.get("fingerprint") == now}


def _read_check(settings: Settings, spec: ModelSpec) -> dict[str, Any] | None:
    path = _paths(settings, spec.domain, spec.model)["check"]
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    except ValueError:
        return None


# Run ---------------------------------------------------------------------------------------------

def run_model(settings: Settings, domain: str, model: str, engine: str | None = None,
              log_id: str | None = None, params: dict[str, Any] | None = None, all_rows: bool = False,
              published: bool = False, started_by: str | None = None) -> dict[str, Any]:
    """Build the saved model and write <layer>.<model>; failing active tests stop the write. On the Spark
    engine the table is written to the Spark catalog (D66). A model with a load block merges, appends or
    rebuilds as declared, and audits before it publishes (D94, D115). `all_rows`: build all rows now, also when the
    model builds only the changed ones (D192). `published`: not the draft. `started_by`: what started a run that no person
    asked for, whose record then also has an error that PRISM does not expect (D211)."""
    from prism.core import fill_history, run_log  # fill_history imports this module

    fill_history.wait_for_it(settings, domain, model)
    with run_log.capture(log_id or f"model-{uuid.uuid4().hex[:12]}"), code_lists.as_now():  # always captured: the run keeps its log
        return _run_model(settings, domain, model, catalog.resolve_engine(settings, engine), params, all_rows, published,
                          started_by)


def _run_model(settings: Settings, domain: str, model: str, name: str,
               values: dict[str, Any] | None = None, all_rows: bool = False, published: bool = False,
               started_by: str | None = None) -> dict[str, Any]:
    from prism.core import run_log

    spec, status = load_model(settings, domain, model, prefer_draft=not published)
    started = datetime.now(timezone.utc)
    run_id = uuid.uuid4().hex[:12]
    record: dict[str, Any] = {"run_id": run_id, "started": started.isoformat(), "spec_status": status,
                              "table": f"{spec.layer}.{spec.model}", "engine": name, "mode": spec.build.mode,
                              **({"started_by": started_by} if started_by else {})}
    load = spec.load
    if load is not None:
        record["load"] = load.model_dump()
    log(f"Run {spec.layer}.{spec.model} on the {name} engine")
    try:
        record["built_from"] = rows_print(settings, spec)
        if reads_live(spec) and not (values or {}).get("business_date") and (day := live_model.business_date(settings, spec)):
            values = {**(values or {}), "business_date": day}
        params = model_steps.resolve_params(spec, values, run_id=run_id)
        record["params"] = {k: catalog._json_value(v) for k, v in params.items()}
        if reads_live(spec):
            record["live"] = live_model.read_up_to(settings, spec, name)
        with _model_session(settings, name) as engine, ExitStack() as run:
            _check_tables(settings, engine, spec)
            in_spark = is_spark(engine) and load is not None and load.pattern in ("merge", "append")
            rebuild = _rebuild(settings, engine, spec, params, started, all_rows) \
                if load is not None and load.rebuild == "changed" else None
            ops = run.enter_context(_LocalOps(settings, engine, spec)) if rebuild is not None and not in_spark else None
            built = run.enter_context(_build_in_spark(settings, engine, spec, params, rebuild)) if in_spark else \
                _build(settings, engine, spec, params=params, rebuild=rebuild, ops=ops)
            record.update(about_build(built))
            wap = load is not None and load.publish == "wap"
            if why := why_not_written(spec, built, few=rebuild is not None and not rebuild.all_rows):
                record.update(why)
            elif load is None:
                record.update(_write_full_rebuild(engine, spec, built["output"], started))
            else:
                record.update(_write_in_spark(engine, spec, load, built, started, rebuild) if in_spark else
                              _write_declared(engine, spec, load, built["output"], started, rebuild, ops))
                if wap:
                    record["audit"] = {"status": "passed", "checks": len(built["tests"]), "failed": []}
                    record["message"] = (f"Audited {len(built['tests'])} checks on the staged result, then "
                                         f"published. " + record["message"])
                if warned := [t["name"] for t in built["tests"] if t["status"] == "warned"]:
                    record["message"] += f" {len(warned)} {'check gives' if len(warned) == 1 else 'checks give'} a warning: {', '.join(warned)}."
                    said = {f"{c.column}_codes" for c in spec.codes}  # this one names the codes that a person has to add
                    record["message"] += "".join(f" {t['message']}." for t in built["tests"] if t["name"] in said and t["name"] in warned)
    except model_steps.StepError as exc:
        record.update(status="failed", message=str(exc), tests=[], inputs=[], rows_out=0)
    except (ModelError, model_history.HistoryError, catalog.NotFound, catalog.EngineUnavailable) as exc:
        record.update(status="failed", message=str(exc), tests=[], inputs=[], rows_out=0)
    except Exception:
        if started_by is None:
            raise
        logging.getLogger("prism").exception("run of %s.%s, started by a %s", domain, model, started_by)
        record.update(status="failed", message="PRISM could not finish this run. See App logs for the error.", tests=[],
                      inputs=[], rows_out=0)
    finish_record(settings, domain, model, record)
    return record


def about_build(built: dict[str, Any]) -> dict[str, Any]:
    """What a run records of its build."""
    out = {"inputs": [{k: i[k] for k in ("alias", "ref", "rows", "source", "missing_columns") if i.get(k) is not None}
                      for i in built["inputs"]],
           "tests": [{k: t[k] for k in ("name", "status", "message")} for t in built["tests"]], "rows_out": built["rows"]}
    if built["steps"]:
        out["steps"] = [{k: st.get(k) for k in ("name", "type", "rows")} for st in built["steps"] if not st.get("unused")]
    return out


def why_not_written(spec: ModelSpec, built: dict[str, Any], few: bool = False) -> dict[str, Any] | None:
    """What a run says when the rows that it built are not written: there are none, or a check failed. `few`: it built only the
    changed rows, and these can be none."""
    load = spec.load
    if load is not None and built["rows"] == 0 and load.when_no_rows != "succeed_empty" and not few:
        if load.when_no_rows == "skip":
            return {"status": "skipped", "message": "The model produced no rows; nothing written (when_no_rows: skip)."}
        return {"status": "failed", "message": "The model produced no rows (when_no_rows: fail)."}
    failed = [t["name"] for t in built["tests"] if t["status"] in ("failed", "error")]
    if not failed:
        return None
    wap = load is not None and load.publish == "wap"
    prefix = "Audit failed, nothing published" if wap else "Stopped before writing"
    # A test of a model behind a live mart says itself what to correct (D211).
    behind = [t["message"] for t in built["tests"] if t["name"] in failed and t.get("follows")]
    named = [t["name"] for t in built["tests"] if t["name"] in failed and not t.get("follows")]
    why = [*([f"{', '.join(named)} failed"] if named else []), *behind]
    return {"status": "failed", "message": f"{prefix}: {'. '.join(why)}.",
            **({"audit": {"status": "failed", "checks": len(built["tests"]), "failed": failed}} if wap else {})}


def finish_record(settings: Settings, domain: str, model: str, record: dict[str, Any]) -> None:
    """The last lines of a run, and its place beside the earlier runs of the model."""
    from prism.core import run_log

    log(record["message"], "info" if record["status"] in ("passed", "skipped") else "error")
    record["log"] = run_log.lines_since(0)
    record["finished"] = datetime.now(timezone.utc).isoformat()
    path = _paths(settings, domain, model)["runs"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def rows_print(settings: Settings, spec: ModelSpec) -> str:
    """Of what decides the rows of a model: its own text, and for a live mart also the SQL of the models it follows."""
    return changed_rows.model_print(live_model.expanded(settings, spec))


def _ms(ts: datetime) -> datetime:
    return ts.replace(microsecond=(ts.microsecond // 1000) * 1000)


def _write_full_rebuild(engine, spec: ModelSpec, output: pa.Table, started: datetime) -> dict[str, Any]:
    """No load block: rebuild in full, keeping created_ts per key (D51)."""
    rows = output.to_pylist()
    old = engine.load_arrow(spec.layer, spec.model)
    created = {}
    if old is not None and "key_hash" in old.schema.names:
        created = dict(zip(old.column("key_hash").to_pylist(), old.column("created_ts").to_pylist()))
    now = _ms(started)
    hashes = [key_hash(r, spec.key) for r in rows]
    ts = pa.timestamp("us", tz="UTC")
    out = output.append_column(pa.field("key_hash", pa.string()), pa.array(hashes, pa.string()))
    out = out.append_column(pa.field("created_ts", ts), pa.array([created.get(h, now) for h in hashes], ts))
    out = out.append_column(pa.field("updated_ts", ts), pa.array([now] * len(rows), ts))
    engine.replace_table(spec.layer, spec.model, out, **_says_keys(engine, spec)[1])
    kept = sum(1 for h in hashes if h in created)
    return {"status": "passed", "message": f"Wrote {len(rows)} rows to {spec.layer}.{spec.model} "
                                           f"({len(rows) - kept} new keys, {kept} kept)."}


def _write_declared(engine, spec: ModelSpec, load: Any, output: pa.Table, started: datetime,
                    rebuild: changed_rows.Rebuild | None = None, ops: "_LocalOps | None" = None) -> dict[str, Any]:
    """merge, full or append as the load block says, with record-hash change detection (D94).

    The result is computed in memory and the table is rewritten: for the local engine, and for `full` on Spark.
    `_write_in_spark` gives the same rows with a MERGE. When `rebuild` built only the touched rows, a missing key is
    removed only when it was touched (D192)."""
    now = _ms(started)
    if load.table_format != table_format.DEFAULT and engine.name == "local_iceberg":
        log(table_format.local_only(f"{spec.layer}.{spec.model}"))
    business = [c for c in output.schema.names]
    ts = pa.timestamp("us", tz="UTC")
    said, says = _says_keys(engine, spec)
    keep = model_history.Keep.of(engine.settings, spec, now, dict(_types_of(output)), surrogate_keys.says(engine.settings, spec, said))
    old = engine.load_arrow(spec.layer, spec.model, versions=keep is not None)
    if old is not None and "key_hash" not in old.schema.names:
        old = None
    if old is not None:
        _check_links(engine.settings, spec, old.schema.names, said)
        old = old if keep else surrogate_keys.filled(engine.settings, spec, old, said, versions=False)
    versions = model_history.Local(keep, old, engine.table_says(spec.layer, spec.model), business,
                                   engine.table_says(spec.layer, spec.model, model_history.VERSION_NUMBER)) if keep else None
    old_rows = versions.rows if versions else old.to_pylist() if old is not None else []
    if old_rows and "record_hash" not in old.schema.names:
        for r in old_rows:
            r["record_hash"] = record_hash(r, business)
    counts = {"inserted": 0, "updated": 0, "unchanged": 0, "deleted": 0}
    detect = load.change_detection == "record_hash"
    changes: list[dict[str, Any]] = []
    if load.pattern == "append":
        rows = [dict(r) for r in old_rows]
        for r in output.to_pylist():
            rows.append({**r, "key_hash": key_hash(r, spec.key), "record_hash": record_hash(r, business),
                         "created_ts": now, "updated_ts": now})
        counts["inserted"] = output.num_rows
    else:
        by_key = {r["key_hash"]: r for r in old_rows}
        produced: dict[str, dict[str, Any]] = {}
        given: dict[str, tuple[str, dict[str, Any]]] = {}  # one row for each key: the lowest record hash
        for r in output.to_pylist():
            kh, rh = key_hash(r, spec.key), record_hash(r, business)
            if kh not in given or rh < given[kh][0]:
                given[kh] = (rh, r)
        if len(given) < output.num_rows:
            log(repeated_keys(output.num_rows - len(given)), "warn")
        for kh, (rh, r) in given.items():
            prev = by_key.get(kh)
            if prev is None:
                produced[kh] = {**r, "key_hash": kh, "record_hash": rh, "created_ts": now, "updated_ts": now}
                if versions:
                    produced[kh] = versions.first(produced[kh])
                counts["inserted"] += 1
                changes.append({"key_hash": kh, "change_type": change_list.NEW})
            elif detect and prev.get("record_hash") == rh:
                kept = {c: prev[c] for c, v in r.items() if v in (None, "") and prev.get(c) in (None, "") and c in prev}
                produced[kh] = {**r, **kept, "key_hash": kh, "record_hash": rh, "created_ts": prev["created_ts"],
                                "updated_ts": prev["updated_ts"]}
                if versions:
                    produced[kh] = versions.same(prev, produced[kh])
                counts["unchanged"] += 1
            else:
                produced[kh] = {**r, "key_hash": kh, "record_hash": rh, "created_ts": prev["created_ts"],
                                "updated_ts": now}
                if versions:
                    produced[kh] = versions.changed(prev, produced[kh])
                counts["updated"] += 1
                changes.append({"key_hash": kh, "change_type": change_list.CHANGED})
        drop_missing = load.pattern == "full" or load.delete_missing
        few = set(rebuild.old["key_hash"].to_pylist()) if rebuild is not None and not rebuild.all_rows else None
        rows = []
        gone = []
        for kh, prev in by_key.items():
            if kh in produced:
                continue
            if drop_missing and (few is None or kh in few):
                counts["deleted"] += 1
                changes.append({"key_hash": kh, "change_type": change_list.GONE})
                gone.append(prev)
                if versions:
                    versions.gone(prev)
            else:
                rows.append(prev)
        rows += list(produced.values())
    fields = list(output.schema) + [pa.field("key_hash", pa.string()), pa.field("record_hash", pa.string()),
                                    pa.field("created_ts", ts), pa.field("updated_ts", ts)]
    schema = pa.schema(fields)
    table = versions.table(output.schema, rows) if versions else \
        pa.Table.from_pylist([{f.name: r.get(f.name) for f in fields} for r in rows], schema=schema)
    if versions:
        says = {"says": versions.properties(table)}
    if rebuild is None:
        alike = old is not None and len(old_rows) == len(rows) and not (
            counts["inserted"] or counts["updated"] or counts["deleted"]) and _types_of(old) == _types_of(table) and (
            not versions or versions.before == keep.print) and says.get("says", {}).get(model_history.KEYS, "") == (said or "")
        if not alike:  # a run that changes no row makes no save, as on Spark
            engine.replace_table(spec.layer, spec.model, table, **says)
    else:
        # With `change_detection: none` a row with the same values is written again, and was not wrong
        written = [r for kh, r in produced.items()
                   if kh not in by_key or by_key[kh].get("record_hash") != r["record_hash"]] + gone
        rebuild.compared(pa.Table.from_pylist([{k: r[k] for k in spec.key} for r in written],
                                              schema=pa.schema([output.schema.field(k) for k in spec.key])), ops)
        engine.replace_table(spec.layer, spec.model, table, place=rebuild.place(len(rows)), load=rebuild.load,
                             changes=changes, **says)
    return _written(spec, load, counts, len(rows), rebuild, output.num_rows, versions.counts if versions else None)


def _check_links(settings: Settings, spec: ModelSpec, columns: Iterable[str], said: str | None) -> None:
    try:
        surrogate_keys.check_links(settings, spec, columns, said)
    except surrogate_keys.LinkError as exc:
        raise ModelError(str(exc)) from exc


def _says_keys(engine, spec: ModelSpec) -> tuple[str | None, dict[str, Any]]:
    """What the table says about its keys and links, and what a run gives it to say (D216). Nothing for a model without any."""
    said = engine.table_says(spec.layer, spec.model, model_history.KEYS)
    now = surrogate_keys.says(engine.settings, spec, said)
    return said, {"says": {model_history.KEYS: now}} if now or said else {}


def _types_of(table: pa.Table) -> list[tuple[str, str]]:
    return [(f.name, spec_type(f.type)) for f in table.schema]


def _write_in_spark(engine, spec: ModelSpec, load: Any, built: dict[str, Any], started: datetime,
                    rebuild: changed_rows.Rebuild | None = None) -> dict[str, Any]:
    """merge or append on the Spark engine: only the new, changed and gone rows are written (D191)."""
    from prism.engine.spark_iceberg import RowsDoNotFit

    rows = built["frame"]
    types = {c: t for c, t in rows.dtypes if c not in MODEL_COLUMNS}
    said, says = _says_keys(engine, spec)
    keep = model_history.Keep.of(engine.settings, spec, _ms(started), types, surrogate_keys.says(engine.settings, spec, said))
    with _spark_errors():
        if spec.links and (stored := engine.table_frame(spec.layer, spec.model, versions=True)) is not None:
            _check_links(engine.settings, spec, stored.columns, said)
        if load.pattern == "merge":
            texts = {f.name for f in rows.schema.fields if f.dataType.typeName() == "string"}
            unique = any(t["name"] == "key_unique" and t["status"] == "passed" for t in built["tests"])
            if not unique or texts & set(spec.key):  # the test does not see that '' and a blank make the same key
                rows = engine.one_of_each_key(rows, built["rows"])
        try:
            counts, total, versions = engine.write_model(spec.layer, spec.model, rows, spec.key, _ms(started),
                                               pattern=load.pattern, detect=load.change_detection == "record_hash",
                                               delete_missing=load.delete_missing, rebuild=rebuild, ops=built["ops"],
                                               wanted=load.table_format, keep=keep, **says, with_numbers=lambda old:
                                               surrogate_keys.filled_in_spark(engine.settings, spec, old, versions=False))
        except (RowsDoNotFit, model_history.HistoryError) as exc:
            raise ModelError(str(exc)) from exc
    return _written(spec, load, counts, total, rebuild, built["rows"], versions)


def _written(spec: ModelSpec, load: Any, counts: dict[str, int], rows: int,
             rebuild: changed_rows.Rebuild | None = None, built: int = 0,
             versions: model_history.Counts | None = None) -> dict[str, Any]:
    in_table = versions.said() if versions else f"{rows} {'row' if rows == 1 else 'rows'} in the table."
    kept = {"versions": versions.record()} if versions else {}
    msg = (f"{load.pattern.capitalize()} into {spec.layer}.{spec.model}: {counts['inserted']} inserted, "
           f"{counts['updated']} updated, {counts['unchanged']} unchanged, {counts['deleted']} removed; "
           f"{in_table}")
    if rebuild is None:
        return {"status": "passed", "message": msg, "counts": counts, **kept}
    record = rebuild.record(built, rows)
    text = changed_rows.said(record)
    log(text, "warn" if record.get("corrected") else "info")
    return {"status": "passed", "message": f"{text} {msg}", "counts": counts, "built": record, **kept}


def model_data(settings: Settings, domain: str, model: str, limit: int = PREVIEW_ROWS,
               engine: str | None = None) -> dict[str, Any]:
    """The latest rows of a model's table, and how many old versions it keeps (None: it keeps none, D214)."""
    spec, _ = load_model(settings, domain, model)
    on_spark = catalog.resolve_engine(settings, engine) == "spark"
    out = {"table": f"{spec.layer}.{spec.model}", **({"engine": "spark"} if on_spark else {})}
    counted = None
    if on_spark:  # read without a JVM (D66)
        from prism.engine.spark_iceberg import read_spark_layer, static_table

        found = read_spark_layer(settings, spec.layer, spec.model, limit)
        columns, rows, total = found if found else ([], [], 0)
        if found:
            counted = model_history.count(settings, static_table(settings, spec.layer, spec.model))
    else:
        with catalog.engine_session(settings) as eng:
            table = eng.load_arrow(spec.layer, spec.model)
            counted = eng.count_versions(spec.layer, spec.model)
        columns, rows, total = (table.schema.names, table.slice(0, limit).to_pylist(), table.num_rows) if table is not None \
            else ([], [], 0)
    return {**out, "columns": columns, "rows": [{k: catalog._json_value(v) for k, v in r.items()} for r in rows], "total": total,
            "old_versions": counted[1] if counted else None}


# Rule-based suggestion ---------------------------------------------------------------------------

def default_alias(ref: str, taken: set[str]) -> str:
    """Short readable alias: initials of the name's words (gl_journal_line -> gjl), made unique."""
    words = [w for w in ref.split("_") if w]
    alias = "".join(w[0] for w in words) if len(words) > 1 else (words[0] if words else ref)  # one word is not cut (D228)
    if not alias[0].isalpha():
        alias = "t" + alias
    base, n = alias, 2
    while alias in taken or alias in RESERVED:
        alias, n = f"{base}{n}", n + 1
    return alias


def rename_input_from_client(build: dict[str, Any], old: str, new: str) -> dict[str, Any]:
    """Another short name for an input, carried into the SQL or the steps of a model that the page holds (D228)."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", new) or new in RESERVED:
        raise ModelError(f"{new or 'An empty text'} cannot be a short name. Use small letters, numbers and _, start with "
                         "a letter, and take no word of SQL.")
    changed, notes = input_rename.rename_input(Build.model_validate(build), old, new)
    return {"build": changed.model_dump(mode="json", by_alias=True, exclude_none=True), "notes": notes}


rename_input = input_rename.rename_input


RESERVED = {"as", "at", "by", "do", "if", "in", "is", "of", "on", "or", "to", "all", "and", "any", "asc", "end",
            "for", "not", "set", "top", "use", "desc", "from", "full", "into", "join", "left", "like", "null",
            "only", "over", "some", "then", "true", "case", "cast", "else", "when", "with", "false", "group",
            "inner", "limit", "order", "outer", "right", "table", "union", "using", "where", "select"}


def _columns_of(settings: Settings, domain: str, inp: ModelInput) -> tuple[list[dict[str, Any]], list[str]]:
    if inp.kind == "object":
        spec = catalog.load_table_spec(settings, domain, inp.ref).in_datalake()
        return [{"name": c.name, "type": c.type, "description": c.description} for c in spec.columns], list(spec.key)
    mspec, _ = load_model(settings, domain, inp.ref)
    if mspec.columns:
        return [c.model_dump() for c in mspec.columns], list(mspec.key)
    if mspec.build.mode == "mapping" and mspec.build.mapping:
        return [{"name": c.name, "type": "", "description": c.description} for c in mspec.build.mapping.columns], \
            list(mspec.key)
    with catalog.engine_session(settings) as engine:
        out = _build(settings, engine, mspec)["output"]
    return [{"name": n, "type": "", "description": None} for n in out.schema.names], list(mspec.key)


def _stem(col: str) -> str:
    return re.sub(r"_(id|code|number|key|ref)$", "", col)


def suggest_join_keys(left: list[tuple[str, dict[str, Any]]], right_cols: list[dict[str, Any]], right_key: list[str]
                      ) -> list[dict[str, str]]:
    """Pair the joined input's key columns with columns already in the query: same name first, then a column
    that ends with the key's stem (gross_currency for currency_code)."""
    pairs = []
    for k in right_key:
        hit = next((f"{a}.{c['name']}" for a, c in left if c["name"] == k), None)
        if hit is None:
            stem = _stem(k)
            hit = next((f"{a}.{c['name']}" for a, c in left
                        if stem and stem != k and (c["name"].endswith(f"_{stem}") or c["name"] == stem)), None)
        if hit:
            pairs.append({"left": hit, "right": k})
    if not pairs:  # any shared *_id column
        names = {c["name"] for c in right_cols}
        hit = next(((a, c["name"]) for a, c in left if c["name"] in names and c["name"].endswith("_id")), None)
        if hit:
            pairs.append({"left": f"{hit[0]}.{hit[1]}", "right": hit[1]})
    return pairs


def suggest(settings: Settings, domain: str, model: str, layer: str, inputs: list[dict[str, Any]]
            ) -> dict[str, Any]:
    """A mapping draft: the first input is primary, the others join on suggested keys; all primary columns."""
    catalog.load_domain(settings, domain)
    if not inputs:
        raise ModelError("pick at least one input")
    taken: set[str] = set()
    picked = []
    for raw in inputs:
        alias = raw.get("alias") or default_alias(raw["ref"], taken)
        taken.add(alias)
        picked.append(ModelInput(ref=raw["ref"], alias=alias, kind=raw.get("kind", "object")))
    notes: list[str] = []
    cols_by = {i.alias: _columns_of(settings, domain, i) for i in picked}
    primary = picked[0]
    left = [(primary.alias, c) for c in cols_by[primary.alias][0]]
    joins, targets, names = [], [], set()
    for c in cols_by[primary.alias][0]:
        targets.append({"name": c["name"], "expr": f"{primary.alias}.{c['name']}", "description": c["description"]})
        names.add(c["name"])
    for inp in picked[1:]:
        cols, key = cols_by[inp.alias]
        pairs = suggest_join_keys(left, cols, key)
        if not pairs:
            notes.append(f"No join keys found for {inp.ref}; it is left out of the mapping. Add keys in the Visual tab.")
            continue
        joins.append({"input": inp.alias, "how": "left", "on": pairs})
        notes.append(f"{inp.ref} joins on " + ", ".join(f"{p['left']} = {inp.alias}.{p['right']}" for p in pairs) + ".")
        used = {p["right"] for p in pairs}
        for c in cols:
            if c["name"] in used or c["name"] in AUDIT_COLUMNS:
                continue
            name = c["name"] if c["name"] not in names else f"{inp.alias}_{c['name']}"
            targets.append({"name": name, "expr": f"{inp.alias}.{c['name']}", "description": c["description"]})
            names.add(name)
        left += [(inp.alias, c) for c in cols]
    key = [k for k in cols_by[primary.alias][1] if k in names] or [targets[0]["name"]]
    spec = {
        "spec_version": 1, "domain": domain, "model": model, "layer": layer,
        "description": f"{layer.capitalize()} model built from " + ", ".join(i.ref for i in picked) + ".",
        "owner": "domain owner",
        "inputs": [i.model_dump() for i in picked],
        "build": {"mode": "mapping", "mapping": {"primary": primary.alias, "joins": joins, "filters": [],
                                                  "columns": targets}},
        "key": key, "history": "scd1",
        "tests": {"generated": ["key_unique", "key_not_null", "row_counts"], "business": []},
    }
    ModelSpec.model_validate(spec)
    return {"spec": spec, "notes": notes}
