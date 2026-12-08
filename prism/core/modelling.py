"""Design, preview and run base and master models locally (D50, D51).

Model specs live in the repo under specs/<domain>/models/ (examples) and in the local store
warehouse/_prism/models/<domain>/<model>/ (draft.yaml, published.yaml, runs.jsonl), like source specs (D27).

The local model engine is DuckDB in memory over Arrow tables. Each input is the current state of a catalog
object (its datalake rows, latest row per key) or, when the object has no data yet, a seeded synthetic sample
made from its spec. Preview writes nothing; a run rebuilds the Iceberg table <layer>.<model> in full.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pyarrow as pa
import yaml
from pydantic import ValidationError

from prism.core import catalog
from prism.core.config import Settings
from prism.core.ledger import Ledger
from prism.core.model_spec import (
    ModelInput,
    ModelSpec,
    OutputColumn,
    format_sql,
    model_sql,
)
from prism.core.run_log import log
from prism.core.sample_data import sample_table
from prism.core.spec import ObjectSpec
from prism.core.spec_io import safe_load

PREVIEW_ROWS = 50
FAIL_SAMPLES = 5
MAX_DEPTH = 5
MODELS_DIR = "models"
AUDIT_COLUMNS = {"created_at", "updated_at"}  # source-system audit columns; kept from the primary input only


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


def dump_model(spec: ModelSpec) -> str:
    data = spec.model_dump(mode="json", exclude_none=True)
    if not (data.get("agent") or {}).get("skill") and not (data.get("agent") or {}).get("requirements"):
        data.pop("agent", None)
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=120)


def _read(path: Path) -> ModelSpec:
    return ModelSpec.model_validate(safe_load(path.read_text(encoding="utf-8")))


def _paths(settings: Settings, domain: str, model: str) -> dict[str, Path]:
    local = _local_dir(settings, domain, model)
    return {"draft": local / "draft.yaml", "published": local / "published.yaml",
            "baseline": _baseline_dir(settings, domain) / f"{model}.yaml", "runs": local / "runs.jsonl"}


def model_names(settings: Settings, domain: str) -> list[str]:
    names = {p.stem for p in _baseline_dir(settings, domain).glob("*.yaml")}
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
    for status in order:
        if p[status].exists():
            return _read(p[status]), status
    raise catalog.NotFound(f"model {domain}.{model} not found")


def _runs(settings: Settings, domain: str, model: str) -> list[dict[str, Any]]:
    path = _paths(settings, domain, model)["runs"]
    if not path.exists():
        return []
    runs = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return sorted(runs, key=lambda r: r["started"], reverse=True)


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
        runs = _runs(settings, domain, name)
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
    p = _paths(settings, domain, model)
    return {"spec": spec.model_dump(mode="json"), "status": status, "yaml": dump_model(spec),
            "sql": format_sql(model_sql(spec)), "runs": _runs(settings, domain, model),
            "target_columns": columns, "build_error": build_error,
            "has_published": p["published"].exists() or p["baseline"].exists()}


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


def save_model(settings: Settings, domain: str, data: dict[str, Any]) -> dict[str, Any]:
    """Validate and save as the draft, with its target columns worked out from the build.

    A draft that does not build yet is still saved (without target columns); the detail says why.
    Returns the detail, or raises ValidationError or ModelError.
    """
    catalog.load_domain(settings, domain)
    spec = ModelSpec.model_validate({**data, "domain": domain})
    known = {o for o in catalog._object_paths(settings, domain)}
    for inp in spec.inputs:
        if inp.kind == "object" and inp.ref not in known:
            raise ModelError(f"input {inp.ref!r} is not an object in {domain}")
        if inp.kind == "model" and inp.ref not in model_names(settings, domain):
            raise ModelError(f"input {inp.ref!r} is not a model in {domain}")
    try:
        spec = spec.model_copy(update={"columns": target_columns(settings, spec)})
    except (ModelError, catalog.NotFound):
        spec = spec.model_copy(update={"columns": []})
    path = _paths(settings, domain, spec.model)["draft"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_model(spec), encoding="utf-8")
    return model_detail(settings, domain, spec.model)


def publish_model(settings: Settings, domain: str, model: str) -> dict[str, Any]:
    """Publish the draft. It must build: the published spec always carries its target columns."""
    p = _paths(settings, domain, model)
    if not p["draft"].exists():
        raise ModelError(f"model {domain}.{model} has no draft to publish")
    spec = _read(p["draft"])
    try:
        columns = target_columns(settings, spec)
    except (ModelError, catalog.NotFound) as exc:
        raise ModelError(f"cannot publish {model}: it does not build ({exc})") from exc
    p["published"].write_text(dump_model(spec.model_copy(update={"columns": columns})), encoding="utf-8")
    p["draft"].unlink()
    return model_detail(settings, domain, model)


def discard_draft(settings: Settings, domain: str, model: str) -> dict[str, Any] | None:
    p = _paths(settings, domain, model)
    if p["draft"].exists():
        p["draft"].unlink()
    try:
        return model_detail(settings, domain, model)
    except catalog.NotFound:
        return None


# Inputs ------------------------------------------------------------------------------------------

def _loaded_tables(settings: Settings) -> set[str]:
    return {r.get("table") for r in Ledger(settings.warehouse).runs() if r.get("status") not in (None, "failed")}


def input_catalog(settings: Settings, domain: str) -> dict[str, Any]:
    """What the page can pick: every source object (with columns, key and whether data is loaded) and models."""
    loaded = _loaded_tables(settings)
    objects = []
    for spec in catalog.live_specs(settings, domain):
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


def _input_table(settings: Settings, engine, con, domain: str, inp: ModelInput, depth: int
                 ) -> tuple[pa.Table, str]:
    if inp.kind == "object":
        spec = catalog.load_object(settings, domain, inp.ref)
        dl = engine.load_arrow("datalake", spec.table_name)
        if dl is not None and dl.num_rows:
            return _current_state(con, spec, dl, settings), "datalake"
        return sample_table(spec), "synthetic"
    mspec, _ = load_model(settings, domain, inp.ref)
    if depth >= MAX_DEPTH:
        raise ModelError(f"models nest more than {MAX_DEPTH} deep (is there a cycle through {inp.ref}?)")
    built = engine.load_arrow(mspec.layer, mspec.model)
    if built is not None and built.num_rows:
        return built, f"{mspec.layer} table"
    return _build(settings, engine, mspec, depth + 1)["output"], "computed"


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
        return sqlglot.transpile(sql, read="duckdb", write="spark", pretty=True)[0]
    except sqlglot.errors.ParseError as exc:
        raise ModelError(f"SQL cannot be converted to Spark SQL: {exc}") from exc


def _spark_inputs(settings: Settings, engine, spec: ModelSpec, depth: int) -> tuple[dict[str, Any], list[dict]]:
    """Each input as a Spark DataFrame: an object's current rows in the Spark datalake (else its synthetic
    sample), a model's Spark table (else the model built on Spark)."""
    views: dict[str, Any] = {}
    info = []
    for inp in spec.inputs:
        if inp.kind == "object":
            ospec = catalog.load_object(settings, spec.domain, inp.ref)
            df, source = engine.current_state(ospec), "spark datalake"
            if df is None:
                df, source = engine.frame_from_arrow(sample_table(ospec)), "synthetic"
        else:
            mspec, _ = load_model(settings, spec.domain, inp.ref)
            if depth >= MAX_DEPTH:
                raise ModelError(f"models nest more than {MAX_DEPTH} deep (is there a cycle through {inp.ref}?)")
            df, source = engine.table_frame(mspec.layer, mspec.model), f"spark {mspec.layer} table"
            if df is None:
                df, source = engine.frame_from_arrow(_build(settings, engine, mspec, depth + 1)["output"]), "computed"
        views[inp.alias] = df
        log(f"Input {inp.alias} ({inp.ref}): {df.count()} rows from the {source}")
        info.append({"alias": inp.alias, "ref": inp.ref, "kind": inp.kind, "rows": None, "source": source,
                     "columns": df.columns})
    return views, info


def _build(settings: Settings, engine, spec: ModelSpec, depth: int = 0) -> dict[str, Any]:
    """Run the model SQL over its inputs; returns output and inputs (Arrow) plus join warnings. On the Spark
    engine the SQL runs in Spark SQL over the Spark tables; tests and join checks then run on the result."""
    duckdb = _duckdb()
    sql = model_sql(spec)
    check_select(sql)
    con = _connect()
    try:
        inputs: dict[str, pa.Table] = {}
        info = []
        engine_sql = None
        if is_spark(engine):
            views, info = _spark_inputs(settings, engine, spec, depth)
            engine_sql = spark_sql(sql)
            log(f"Running the model SQL in Spark SQL:\n{engine_sql}")
            try:
                output = _utc(engine.run_sql(engine_sql, views))
            except Exception as exc:  # noqa: BLE001 - Spark analysis errors come back as the model's error
                raise ModelError(f"Spark SQL failed: {_clean(exc).splitlines()[0]}") from exc
            log(f"Spark SQL returned {output.num_rows} rows")
            for i in info:
                inputs[i["alias"]] = _utc(engine.to_arrow(views[i["alias"]]))
                i["rows"] = inputs[i["alias"]].num_rows
        else:
            for inp in spec.inputs:
                table, source = _input_table(settings, engine, con, spec.domain, inp, depth)
                inputs[inp.alias] = table
                info.append({"alias": inp.alias, "ref": inp.ref, "kind": inp.kind, "rows": table.num_rows,
                             "source": source, "columns": table.schema.names})
        for alias, table in inputs.items():
            con.register(alias, table)
        _lock(con)
        if not is_spark(engine):
            try:
                output = _utc(_as_table(con.sql(sql).to_arrow_table()))
            except duckdb.Error as exc:
                raise ModelError(f"SQL failed: {_clean(exc)}") from exc
        missing = [k for k in spec.key if k not in output.schema.names]
        if missing:
            raise ModelError(f"key columns {missing} are not in the output (columns: {output.schema.names})")
        warnings = _join_warnings(con, spec) if spec.build.mode == "mapping" else []
        con.register("__out", output)
        tests = _tests(con, spec, output, info)
    finally:
        con.close()
    for t in tests:
        log(f"Test {t['name']}: {t['status']}: {t['message']}",
            "error" if t["status"] in ("failed", "error") else "warn" if t["status"] == "warned" else "info")
    return {"sql": sql, "engine_sql": engine_sql, "output": output, "inputs": info, "warnings": warnings,
            "tests": tests}


def _join_warnings(con, spec: ModelSpec) -> list[dict[str, Any]]:
    m = spec.build.mapping
    assert m is not None
    out = []
    frm = f"FROM {m.primary}"
    before = con.execute(f"SELECT count(*) {frm}").fetchall()[0][0]
    for j in m.joins:
        cond = " AND ".join(f"{k.left} = {j.input}.{k.right}" for k in j.on)
        unmatched = con.execute(
            f"SELECT count(*) {frm} LEFT JOIN (SELECT *, 1 AS __m FROM {j.input}) AS {j.input} ON {cond} "
            f"WHERE {j.input}.__m IS NULL").fetchall()[0][0]
        frm += f" {'LEFT JOIN' if j.how == 'left' else 'JOIN'} {j.input} ON {cond}"
        after = con.execute(f"SELECT count(*) {frm}").fetchall()[0][0]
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


def _rows(table: pa.Table) -> list[dict[str, Any]]:
    return [{k: catalog._json_value(v) for k, v in r.items()} for r in table.to_pylist()]


def _tests(con, spec: ModelSpec, output: pa.Table, inputs: list[dict[str, Any]]) -> list[dict[str, Any]]:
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
        status = "passed" if output.num_rows else "warned"
        results.append({"name": "row_counts", "kind": "generated", "status": status, "failed_rows": 0, "samples": [],
                        "message": f"output {output.num_rows} rows; inputs: {counts}"})
    for rule in spec.tests.business:
        bad = "failed" if rule.status == "active" else "warned"
        where = f"NOT coalesce(({rule.rule}), TRUE)"
        try:
            check_select(f"SELECT * FROM __out WHERE {where}")
            n = con.execute(f"SELECT count(*) FROM __out WHERE {where}").fetchall()[0][0]
            samples = _as_table(con.sql(f"SELECT * FROM __out WHERE {where} LIMIT {FAIL_SAMPLES}").to_arrow_table())
        except (duckdb.Error, ModelError) as exc:
            results.append({"name": rule.name, "kind": "business", "status": "error", "failed_rows": 0, "samples": [],
                            "rule": rule.rule, "message": f"rule does not run: {_clean(exc)}"})
            continue
        results.append({"name": rule.name, "kind": "business", "status": bad if n else "passed", "failed_rows": n,
                        "rule": rule.rule, "samples": _rows(samples),
                        "message": f"{n} rows break the rule" if n else "every row meets the rule"})
    return results


def preview(settings: Settings, domain: str, data: dict[str, Any], limit: int = PREVIEW_ROWS,
            engine: str | None = None, log_id: str | None = None) -> dict[str, Any]:
    """Validate and build without writing. Never raises for a bad model: errors come back in the result.
    engine: local (DuckDB, default) or spark (Spark SQL over the Spark tables, D66)."""
    from prism.core import run_log

    with run_log.capture(log_id):
        return _preview(settings, domain, data, limit, engine)


def _preview(settings: Settings, domain: str, data: dict[str, Any], limit: int, engine: str | None
             ) -> dict[str, Any]:
    catalog.load_domain(settings, domain)
    try:
        spec = ModelSpec.model_validate({**data, "domain": domain})
    except ValidationError as exc:
        return {"ok": False, "errors": validation_errors(exc), "error": None}
    sql = model_sql(spec)
    name = catalog.resolve_engine(settings, engine)
    log(f"Verify {spec.layer}.{spec.model} on the {name} engine")
    try:
        with _model_session(settings, name) as eng:
            built = _build(settings, eng, spec)
    except (ModelError, catalog.NotFound, catalog.EngineUnavailable) as exc:
        log(str(exc), "error")
        return {"ok": False, "errors": [], "error": str(exc), "sql": format_sql(sql), "engine": name}
    out = built["output"]
    targets = [c.model_dump() for c in target_columns(settings, spec, out)]
    return {"ok": True, "errors": [], "error": None, "sql": format_sql(built["sql"]), "inputs": built["inputs"],
            "columns": [{"name": f.name, "type": str(f.type)} for f in out.schema], "target_columns": targets,
            "rows": _rows(out.slice(0, limit)), "row_count": out.num_rows,
            "warnings": built["warnings"], "tests": built["tests"], "yaml": dump_model(spec), "engine": name,
            "engine_sql": built["engine_sql"]}


@contextmanager
def _model_session(settings: Settings, engine: str):
    """An engine session; on Spark, Spark stages and log lines go to the live log too."""
    with catalog.engine_session(settings, engine) as eng:
        monitor = getattr(eng, "monitor", None)
        with (monitor() if monitor else nullcontext()):
            yield eng


# Run ---------------------------------------------------------------------------------------------

def _key_hash(row: dict[str, Any], key: list[str]) -> str:
    parts = ["" if row.get(k) is None else str(row[k]) for k in key]
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def run_model(settings: Settings, domain: str, model: str, engine: str | None = None,
              log_id: str | None = None) -> dict[str, Any]:
    """Build the saved model and rebuild <layer>.<model>; failing active tests stop the write. On the Spark
    engine the table is written to the Spark catalog (D66)."""
    from prism.core import run_log

    with run_log.capture(log_id or f"model-{uuid.uuid4().hex[:12]}"):  # always captured: the run keeps its log
        return _run_model(settings, domain, model, catalog.resolve_engine(settings, engine))


def _run_model(settings: Settings, domain: str, model: str, name: str) -> dict[str, Any]:
    from prism.core import run_log

    spec, status = load_model(settings, domain, model)
    started = datetime.now(timezone.utc)
    record: dict[str, Any] = {"run_id": uuid.uuid4().hex[:12], "started": started.isoformat(), "spec_status": status,
                              "table": f"{spec.layer}.{spec.model}", "engine": name}
    log(f"Run {spec.layer}.{spec.model} on the {name} engine")
    try:
        with _model_session(settings, name) as engine:
            built = _build(settings, engine, spec)
            failed = [t["name"] for t in built["tests"] if t["status"] in ("failed", "error")]
            record.update(inputs=[{k: i[k] for k in ("alias", "ref", "rows", "source")} for i in built["inputs"]],
                          tests=[{k: t[k] for k in ("name", "status", "message")} for t in built["tests"]],
                          rows_out=built["output"].num_rows)
            if failed:
                record.update(status="failed", message=f"Stopped before writing: {', '.join(failed)} failed.")
            else:
                rows = built["output"].to_pylist()
                old = engine.load_arrow(spec.layer, spec.model)
                created = {}
                if old is not None and "key_hash" in old.schema.names:
                    created = dict(zip(old.column("key_hash").to_pylist(), old.column("created_ts").to_pylist()))
                now = started.replace(microsecond=(started.microsecond // 1000) * 1000)
                hashes = [_key_hash(r, spec.key) for r in rows]
                ts = pa.timestamp("us", tz="UTC")
                out = built["output"].append_column(pa.field("key_hash", pa.string()), pa.array(hashes, pa.string()))
                out = out.append_column(pa.field("created_ts", ts), pa.array([created.get(h, now) for h in hashes], ts))
                out = out.append_column(pa.field("updated_ts", ts), pa.array([now] * len(rows), ts))
                engine.replace_table(spec.layer, spec.model, out)
                kept = sum(1 for h in hashes if h in created)
                record.update(status="passed", message=f"Wrote {len(rows)} rows to {spec.layer}.{spec.model} "
                                                       f"({len(rows) - kept} new keys, {kept} kept).")
    except (ModelError, catalog.NotFound, catalog.EngineUnavailable) as exc:
        record.update(status="failed", message=str(exc), tests=[], inputs=[], rows_out=0)
    log(record["message"], "info" if record["status"] == "passed" else "error")
    record["log"] = run_log.lines_since(0)
    record["finished"] = datetime.now(timezone.utc).isoformat()
    path = _paths(settings, domain, model)["runs"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")
    return record


def model_data(settings: Settings, domain: str, model: str, limit: int = PREVIEW_ROWS,
               engine: str | None = None) -> dict[str, Any]:
    spec, _ = load_model(settings, domain, model)
    if catalog.resolve_engine(settings, engine) == "spark":  # read without a JVM (D66)
        from prism.engine.spark_iceberg import read_spark_layer

        found = read_spark_layer(settings, spec.layer, spec.model, limit)
        columns, rows, total = found if found else ([], [], 0)
        return {"table": f"{spec.layer}.{spec.model}", "engine": "spark", "columns": columns,
                "rows": [{k: catalog._json_value(v) for k, v in r.items()} for r in rows], "total": total}
    with catalog.engine_session(settings) as engine:
        table = engine.load_arrow(spec.layer, spec.model)
    if table is None:
        return {"table": f"{spec.layer}.{spec.model}", "columns": [], "rows": [], "total": 0}
    return {"table": f"{spec.layer}.{spec.model}", "columns": table.schema.names,
            "rows": _rows(table.slice(0, limit)), "total": table.num_rows}


# Rule-based suggestion ---------------------------------------------------------------------------

def default_alias(ref: str, taken: set[str]) -> str:
    """Short readable alias: initials of the name's words (gl_journal_line -> gjl), made unique."""
    words = [w for w in ref.split("_") if w]
    alias = "".join(w[0] for w in words) if len(words) > 1 else ref[:8]
    if not alias[0].isalpha():
        alias = "t" + alias
    base, n = alias, 2
    while alias in taken or alias in RESERVED:
        alias, n = f"{base}{n}", n + 1
    return alias


RESERVED = {"as", "at", "by", "do", "if", "in", "is", "of", "on", "or", "to", "all", "and", "any", "asc", "end",
            "for", "not", "set", "top", "use", "desc", "from", "full", "into", "join", "left", "like", "null",
            "only", "over", "some", "then", "true", "case", "cast", "else", "when", "with", "false", "group",
            "inner", "limit", "order", "outer", "right", "table", "union", "using", "where", "select"}


def _columns_of(settings: Settings, domain: str, inp: ModelInput) -> tuple[list[dict[str, Any]], list[str]]:
    if inp.kind == "object":
        spec = catalog.load_object(settings, domain, inp.ref)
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
