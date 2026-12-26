"""Query panel (D102): read-only SQL over the local test data of a domain, with DuckDB.

After a local run, people want to look at what landed: filter on a condition, join staging to the datalake,
check a base or master model's output against a requirement. This module runs one SELECT at a time over the
Iceberg tables the local runs wrote (staging, datalake, a 1:1 base table, and model tables), and keeps saved
queries per object, model or domain.

Read-only, in layers:
- The SQL must be exactly one statement and DuckDB's own parser must classify it as a SELECT (WITH, FROM-first,
  VALUES, DESCRIBE and SUMMARIZE included). INSERT, UPDATE, DELETE, CREATE, COPY, ATTACH, PRAGMA, SET, EXPLAIN
  and CALL are refused before anything runs.
- The tables the query names are read from Iceberg into memory and handed to a throwaway in-memory DuckDB
  connection. Nothing the connection does can reach the Iceberg tables, the catalog or the workspace.
- File and network access are switched off and the configuration is locked before the SQL runs, so
  `read_csv('/some/file')` or `ATTACH` cannot read anything else on the machine.
- A query is stopped after `TIMEOUT_S` seconds, and at most `MAX_LIMIT` rows come back.

Tables are named `<layer>.<table>`, as in the Iceberg catalog: `staging.x`, `datalake.x`, `base.x`, and a model's
`<layer>.<model>` (base or master). An object's own name works in place of its table name, and a bare name works
when exactly one layer has it. Only the tables of the
domain the panel is open on can be queried. Each engine writes its own tables (D64): `engine` picks the local
PyIceberg tables (default) or the tables the Spark engine wrote, read without starting a JVM.
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa

from prism.core import catalog, change_list, model_history, modelling, standard_columns
from prism.core.config import Settings

DEFAULT_LIMIT = 200
LIMITS = (50, 200, 1000, 5000)  # the panel's choices
MAX_LIMIT = 5000
TIMEOUT_S = 30
MAX_SQL_CHARS = 20000
MAX_SAVED = 200  # per domain
OBJECT_LAYERS = ("staging", "datalake", "base")


class QueryError(ValueError):
    """The query was refused (not a single SELECT, unknown table) or failed in DuckDB; the message says why."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# Tables ------------------------------------------------------------------------------------------------------

def _domain_targets(settings: Settings, domain: str) -> list[dict[str, Any]]:
    """Every table a domain's objects and models can have, whether it exists yet or not."""
    catalog.load_domain(settings, domain)
    out = []
    specs = catalog.live_tables(settings, domain)
    own = {s.table_name for s in specs}
    for spec in specs:
        about = {"kind": "object", "ref": spec.object, "system": spec.source.system}
        out += [{"layer": layer, "table": spec.table_name, **about} for layer in OBJECT_LAYERS]
        if (changes := change_list.table_name(spec.table_name)) not in own:
            out.append({"layer": "datalake", "table": changes, **about,
                        "optional": not spec.datalake.change_list})  # it stays when the list is turned off (D187)
    models = modelling.list_models(settings, domain)
    for m in models:
        try:
            mspec, _ = modelling.load_model(settings, domain, m["model"])
        except (modelling.ModelError, catalog.NotFound):
            continue
        out.append({"layer": mspec.layer, "table": mspec.model, "kind": "model", "ref": mspec.model,
                    "system": f"{mspec.layer} model"})
        if (changes := change_list.table_name(mspec.model)) not in {x["model"] for x in models}:
            out.append({**out[-1], "table": changes, "optional": True})  # shown once a run wrote it (D196)
    return out


class _Reader:
    """Reads Iceberg tables of one engine without creating any (the local catalog, or the Spark warehouse)."""

    def __init__(self, settings: Settings, engine: str):
        self.settings = settings
        self.engine = engine
        self._local = None

    def __enter__(self) -> _Reader:
        if self.engine == "local":
            self._session = catalog.engine_session(self.settings, "local")
            self._local = self._session.__enter__()
        return self

    def __exit__(self, *exc: Any) -> None:
        if self._local is not None:
            self._session.__exit__(*exc)

    def table(self, layer: str, name: str):
        """The pyiceberg table, or None when it does not exist."""
        if self.engine == "local":
            from pyiceberg.exceptions import NoSuchTableError

            try:
                return self._local.catalog.load_table(f"{layer}.{name}")
            except NoSuchTableError:
                return None
        from prism.engine.spark_iceberg import static_table

        return static_table(self.settings, layer, name)

    def arrow(self, tbl, layer: str) -> pa.Table:
        data = standard_columns.arrange(self.settings, layer, tbl.scan().to_arrow())
        if self.engine == "spark":
            from prism.engine.spark_iceberg import ROW_NUMBER

            if ROW_NUMBER in data.column_names:
                data = data.drop_columns([ROW_NUMBER])
        return modelling._utc(data)  # noqa: SLF001 - one UTC rule for every DuckDB result


def _latest_only(settings: Settings, layer: str, tbl) -> str | None:
    """The condition for a base or master table with old versions, else None. In a 1:1 base table a row from before it kept history
    has no mark, and counts as the latest one. (A datalake table keeps them by standard, so it is not named here.)"""
    if model_history.keeps(tbl.properties):
        return model_history.latest_only(settings, tbl)
    flag = settings.scd2("is_current")
    return f"{flag} IS DISTINCT FROM '{settings.scd2_flags['expired']}'" if layer == "base" and flag in tbl.schema().column_names else None


def _describe(settings: Settings, layer: str, tbl) -> dict[str, Any]:
    from prism.engine.spark_iceberg import count_rows

    snap = tbl.current_snapshot()
    try:
        rows = count_rows(settings, tbl) if snap is not None else 0
    except OSError:  # files of the table deleted by hand: the list still opens
        rows = None
    types = {f.name: str(f.field_type) for f in tbl.schema().fields}
    return {
        "rows": rows,
        # A table that keeps old versions (D214): the condition that leaves them out
        **({"latest_only": latest} if (latest := _latest_only(settings, layer, tbl)) else {}),
        "columns": [{"name": new, "type": types[old]}
                    for old, new in standard_columns.arranged(settings, layer, list(types))],
        "snapshot_id": snap.snapshot_id if snap is not None else None,
        "updated": (datetime.fromtimestamp(snap.timestamp_ms / 1000, UTC).isoformat(timespec="seconds")
                    if snap is not None else None),
    }


def list_tables(settings: Settings, domain: str, engine: str | None = None) -> dict[str, Any]:
    """The table browser: every table of the domain's objects and models, with columns and row counts for
    the ones a run has written. Tables not written yet are listed with exists=false."""
    name = catalog.resolve_engine(settings, engine)
    targets = _domain_targets(settings, domain)
    tables = []
    with _Reader(settings, name) as reader:
        for t in targets:
            optional = t.pop("optional", t["kind"] == "object" and t["layer"] == "base")
            tbl = reader.table(t["layer"], t["table"])
            if tbl is None:
                if optional:  # base is optional for objects (D74): only list it once written
                    continue
                tables.append({**t, "name": f"{t['layer']}.{t['table']}", "exists": False, "rows": None,
                               "columns": [], "snapshot_id": None, "updated": None})
                continue
            tables.append({**t, "name": f"{t['layer']}.{t['table']}", "exists": True, **_describe(settings, t["layer"], tbl)})
    return {"domain": domain, "engine": name, "tables": tables, "limits": list(LIMITS),
            "default_limit": DEFAULT_LIMIT, "max_limit": MAX_LIMIT, "timeout_s": TIMEOUT_S}


# Checking the SQL --------------------------------------------------------------------------------------------

def check_read_only(sql: str) -> str:
    """Exactly one statement that DuckDB classifies as a SELECT; returns it without a trailing semicolon."""
    duckdb = modelling._duckdb()  # noqa: SLF001
    text = (sql or "").strip()
    if not text:
        raise QueryError("write a SELECT query first")
    if len(text) > MAX_SQL_CHARS:
        raise QueryError(f"the query is longer than {MAX_SQL_CHARS} characters")
    try:
        statements = duckdb.extract_statements(text)
    except duckdb.Error as exc:
        raise QueryError(f"SQL does not parse: {modelling._clean(exc)}") from exc  # noqa: SLF001
    if len(statements) != 1:
        raise QueryError("run one statement at a time")
    kind = statements[0].type
    if kind != duckdb.StatementType.SELECT:
        word = str(kind).rsplit(".", 1)[-1]
        raise QueryError(f"the query panel is read-only: only SELECT queries run here ({word} was refused)")
    return _strip_end(text)


def _strip_end(text: str) -> str:
    """Drop trailing semicolons and the comments after them, so the query can be wrapped for the row limit."""
    import sqlglot
    from sqlglot.tokens import TokenType

    try:
        tokens = sqlglot.Dialect.get_or_raise("duckdb").tokenize(text)
    except sqlglot.errors.SqlglotError:
        return text.rstrip().rstrip(";").rstrip()
    while tokens and tokens[-1].token_type == TokenType.SEMICOLON:
        tokens.pop()
    return text[: tokens[-1].end + 1].rstrip() if tokens else text


def referenced_tables(sql: str) -> list[tuple[str, str]] | None:
    """(layer, table) pairs the query names, CTE names left out; layer is '' for a bare name. None when sqlglot
    cannot read the query (DuckDB still can): then every table of the domain is made available."""
    import sqlglot
    from sqlglot import exp

    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return None
    if tree is None:
        return None
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    out: list[tuple[str, str]] = []
    for t in tree.find_all(exp.Table):
        name, layer = (t.name or "").lower(), (t.db or "").lower()
        if not name or (not layer and name in ctes):
            continue
        if (layer, name) not in out:
            out.append((layer, name))
    return out


def _resolve(refs: list[tuple[str, str]] | None, existing: dict[tuple[str, str], Any],
             targets: list[dict[str, Any]]
             ) -> tuple[dict[tuple[str, str], Any], dict[tuple[str, str], tuple[str, str]]]:
    """Which tables to load, and the extra names to give them: a bare name (`x` for `datalake.x`) or an object's
    name where its table name differs (`datalake.<object>` for `datalake.<table>`). Raises QueryError for a table
    the domain does not have or that no run has written yet."""
    if refs is None:
        return dict(existing), {}
    # Reversed, so an object's name means its own table and not its change list, which comes after it
    by_ref = {t["ref"]: t["table"] for t in reversed(targets) if t["kind"] == "object"}
    known = {(t["layer"], t["table"]) for t in targets}
    load: dict[tuple[str, str], Any] = {}
    alias: dict[tuple[str, str], tuple[str, str]] = {}
    for layer, name in refs:
        if layer:
            actual = (layer, name) if (layer, name) in known else (layer, by_ref.get(name, name))
            if actual in existing:
                load[actual] = existing[actual]
                if actual != (layer, name):
                    alias[(layer, name)] = actual
            elif actual in known:
                raise QueryError(f"{layer}.{name} has no data yet: run the object or model locally first")
            else:
                raise QueryError(f"no table {layer}.{name} in this domain; pick one from the table browser")
            continue
        table = by_ref.get(name, name)
        matches = sorted(k for k in existing if k[1] in (name, table))
        if len(matches) == 1:
            load[matches[0]] = existing[matches[0]]
            alias[("main", name)] = matches[0]
        elif len(matches) > 1:
            names = ", ".join(f"{a}.{b}" for a, b in matches)
            hint = next((f"{a}.{b}" for a, b in matches if a == "datalake"), f"{matches[0][0]}.{matches[0][1]}")
            raise QueryError(f"{name} is in more than one layer ({names}); write the layer, such as {hint}")
        elif any(t["table"] in (name, table) for t in targets):
            raise QueryError(f"{name} has no data yet: run the object or model locally first")
        # else: a table function, a DuckDB catalog view or a typo; DuckDB reports it
    return load, alias


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


# Running ------------------------------------------------------------------------------------------------------

def _json_rows(table: pa.Table) -> list[dict[str, Any]]:
    return [{k: catalog._json_value(v) for k, v in r.items()} for r in table.to_pylist()]  # noqa: SLF001


def _execute(settings: Settings, domain: str, sql: str, limit: int, engine: str | None,
             count_total: bool = True) -> dict[str, Any]:
    text = check_read_only(sql)
    limit = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
    name = catalog.resolve_engine(settings, engine)
    targets = _domain_targets(settings, domain)
    refs = referenced_tables(text)
    loaded: dict[tuple[str, str], pa.Table] = {}
    used: list[dict[str, Any]] = []
    with _Reader(settings, name) as reader:
        existing = {}
        for t in targets:
            tbl = reader.table(t["layer"], t["table"])
            if tbl is not None:
                existing[(t["layer"], t["table"])] = tbl
        load, aliases = _resolve(refs, existing, targets)
        for (layer, table), tbl in load.items():
            data = reader.arrow(tbl, layer)
            loaded[(layer, table)] = data
            snap = tbl.current_snapshot()
            used.append({"name": f"{layer}.{table}", "rows": data.num_rows,
                         "snapshot_id": snap.snapshot_id if snap is not None else None})

    duckdb = modelling._duckdb()  # noqa: SLF001
    con = modelling._connect()  # noqa: SLF001 - in memory, UTC
    timer = threading.Timer(TIMEOUT_S, con.interrupt)
    started = time.perf_counter()
    try:
        for i, ((layer, table), data) in enumerate(loaded.items()):
            con.register(f"__prism_t{i}", data)
            con.execute(f"CREATE SCHEMA IF NOT EXISTS {_q(layer)}")
            con.execute(f"CREATE VIEW {_q(layer)}.{_q(table)} AS SELECT * FROM __prism_t{i}")
        for (schema, view), (layer, table) in aliases.items():
            con.execute(f"CREATE SCHEMA IF NOT EXISTS {_q(schema)}")
            con.execute(f"CREATE VIEW {_q(schema)}.{_q(view)} AS SELECT * FROM {_q(layer)}.{_q(table)}")
        modelling._lock(con)  # noqa: SLF001 - no files, no network, no changing settings back
        timer.start()
        try:
            result = con.sql(f"SELECT * FROM (\n{text}\n) AS __prism_q LIMIT {limit + 1}")
            out = modelling._as_table(result.to_arrow_table()) if result is not None else pa.table({})  # noqa: SLF001
            truncated = out.num_rows > limit
            out = modelling._utc(out.slice(0, limit))  # noqa: SLF001
            total = out.num_rows
            if truncated and count_total:
                total = con.sql(f"SELECT count(*) FROM (\n{text}\n) AS __prism_q").fetchall()[0][0]
        except duckdb.InterruptException as exc:
            raise QueryError(f"the query was stopped after {TIMEOUT_S} seconds; add a filter or a LIMIT") from exc
        except duckdb.Error as exc:
            raise QueryError(f"SQL failed: {modelling._clean(exc)}") from exc  # noqa: SLF001
    finally:
        timer.cancel()
        con.close()
    return {
        "sql": text, "engine": name, "limit": limit,
        "columns": [{"name": f.name, "type": str(f.type)} for f in out.schema],
        "rows": _json_rows(out), "row_count": out.num_rows, "truncated": truncated,
        "total": total if (not truncated or count_total) else None,
        "elapsed_ms": round((time.perf_counter() - started) * 1000), "tables": used,
    }


def run_query(settings: Settings, domain: str, sql: str, *, limit: int = DEFAULT_LIMIT,
              engine: str | None = None) -> dict[str, Any]:
    """Run one read-only SELECT over the domain's local tables. Returns columns, rows (at most `limit`), whether
    more rows exist and how many, the time taken and the tables read (with their snapshot ids)."""
    return _execute(settings, domain, sql, limit, engine)


EXPECTATIONS = ("no_rows", "some_rows", "row_count")


def check_requirement(settings: Settings, domain: str, sql: str, expect: str = "no_rows",
                      count: int | None = None, engine: str | None = None, requirement: str | None = None,
                      sample: int = 20) -> dict[str, Any]:
    """Check data against a requirement with one SELECT and an expectation:
    - no_rows: the query returns the rows that break the requirement; it passes when there are none,
    - some_rows: it passes when the query returns at least one row (an expected case is present),
    - row_count: it passes when the query returns exactly `count` rows.
    Returns the verdict, the row count and a few sample rows."""
    if expect not in EXPECTATIONS:
        raise QueryError(f"expect must be one of {list(EXPECTATIONS)}")
    if expect == "row_count" and (count is None or count < 0):
        raise QueryError("row_count needs the expected count")
    result = _execute(settings, domain, sql, MAX_LIMIT, engine)
    n = result["total"] if result["total"] is not None else result["row_count"]
    if expect == "no_rows":
        passed, detail = n == 0, ("no rows break it" if n == 0 else f"{n} row{'s' if n != 1 else ''} break it")
    elif expect == "some_rows":
        passed, detail = n > 0, (f"{n} matching row{'s' if n != 1 else ''}" if n else "no matching rows")
    else:
        passed, detail = n == count, f"{n} row{'s' if n != 1 else ''}, expected {count}"
    return {"requirement": (requirement or "").strip()[:600] or None, "sql": result["sql"], "expect": expect,
            "count": count, "status": "passed" if passed else "failed", "rows": n, "detail": detail,
            "columns": result["columns"], "sample": result["rows"][:sample], "engine": result["engine"],
            "tables": result["tables"]}


# Starter queries for "Open in query" ------------------------------------------------------------------------

def _leave_out_old(settings: Settings, layer: str, name: str, engine: str | None) -> str:
    """The WHERE line for a table with old versions. The table can be on one engine only."""
    for eng in dict.fromkeys((engine or "local", "local", "spark")):
        with _Reader(settings, eng) as reader:
            tbl = reader.table(layer, name)
        if tbl is not None:
            latest = _latest_only(settings, layer, tbl)
            return f"WHERE {latest}  -- latest rows only; without this line you also see old versions\n" if latest else ""
    return ""


def starter(settings: Settings, domain: str, *, object: str | None = None,  # noqa: A002 - the link's field
            model: str | None = None, batch_id: str | None = None, layer: str | None = None,
            engine: str | None = None) -> dict[str, Any]:
    """The SQL the panel opens with from an object, run or model page."""
    if model:
        spec, _ = modelling.load_model(settings, domain, model)
        table = f"{spec.layer}.{spec.model}"
        key = ", ".join(spec.key)
        where = _leave_out_old(settings, spec.layer, spec.model, engine)
        sql = f"SELECT *\nFROM {table}\n{where}" + (f"ORDER BY {key}\n" if key else "")
        return {"sql": sql, "table": table, "scope": {"kind": "model", "ref": spec.model}}
    if object:
        spec = catalog.load_table_spec(settings, domain, object)
        layer = layer if layer in OBJECT_LAYERS else "datalake"
        table = f"{layer}.{spec.table_name}"
        if batch_id:
            batch = batch_id.replace("'", "''")
            where = f"= '{batch}'"
            if spec.has_lists:  # a big file or answer loads in parts, each with its number at the end
                where = f"LIKE '{batch}%'"
            sql = f"SELECT *\nFROM {table}\nWHERE {settings.col('batch_id')} {where}\n"
        else:
            sql = f"SELECT *\nFROM {table}\n"
            cur = settings.scd2("is_current")
            if layer == "datalake" and spec.datalake.history == "scd2":
                flag = settings.scd2_flags["current"].replace("'", "''")
                sql += f"WHERE {cur} = '{flag}'  -- current versions only\n"
            elif layer == "base":
                sql += _leave_out_old(settings, layer, spec.table_name, engine)
        return {"sql": sql, "table": table, "scope": {"kind": "object", "ref": spec.object}}
    catalog.load_domain(settings, domain)
    return {"sql": "", "table": None, "scope": {"kind": "domain", "ref": domain}}


# Saved queries ------------------------------------------------------------------------------------------------

SCOPES = ("object", "model", "domain")


def _saved_path(settings: Settings, domain: str) -> Path:
    return settings.warehouse / "_prism" / "queries" / f"{domain}.json"


def _load_saved(settings: Settings, domain: str) -> list[dict[str, Any]]:
    path = _saved_path(settings, domain)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [q for q in data.get("queries", []) if isinstance(q, dict)]


def _write_saved(settings: Settings, domain: str, queries: list[dict[str, Any]]) -> None:
    path = _saved_path(settings, domain)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"queries": queries}, indent=1), encoding="utf-8")
    tmp.replace(path)


def _check_scope(settings: Settings, domain: str, kind: str, ref: str | None) -> str:
    if kind not in SCOPES:
        raise QueryError(f"scope must be one of {list(SCOPES)}")
    if kind == "domain":
        catalog.load_domain(settings, domain)
        return domain
    if not ref:
        raise QueryError(f"a {kind} query needs the {kind} name")
    if kind == "object":
        catalog.load_table_spec(settings, domain, ref)
    else:
        modelling.load_model(settings, domain, ref)
    return ref


def list_saved(settings: Settings, domain: str, kind: str | None = None, ref: str | None = None
               ) -> list[dict[str, Any]]:
    """Saved queries of a domain, newest first; with kind (and ref), only that object's, model's or the domain's."""
    catalog.load_domain(settings, domain)
    out = _load_saved(settings, domain)
    if kind:
        out = [q for q in out if q.get("scope", {}).get("kind") == kind
               and (ref is None or q.get("scope", {}).get("ref") == ref)]
    return sorted(out, key=lambda q: q.get("updated", ""), reverse=True)


def save_query(settings: Settings, domain: str, *, name: str, sql: str, kind: str = "domain",
               ref: str | None = None, description: str | None = None, query_id: str | None = None,
               user: str | None = None) -> dict[str, Any]:
    """Save a query (a new one, or update query_id). The SQL must pass the same read-only check as a run."""
    text = check_read_only(sql)
    title = re.sub(r"\s+", " ", (name or "").strip())[:120]
    if not title:
        raise QueryError("give the query a name")
    ref = _check_scope(settings, domain, kind, ref)
    queries = _load_saved(settings, domain)
    now = _now()
    if query_id:
        for q in queries:
            if q.get("id") == query_id:
                q.update(name=title, sql=text, description=(description or "").strip()[:600] or None,
                         scope={"kind": kind, "ref": ref}, updated=now, updated_by=user)
                _write_saved(settings, domain, queries)
                return q
        raise catalog.NotFound(f"saved query {query_id} not found")
    if len(queries) >= MAX_SAVED:
        raise QueryError(f"this domain already has {MAX_SAVED} saved queries; delete some first")
    entry = {"id": uuid.uuid4().hex[:12], "name": title, "sql": text,
             "description": (description or "").strip()[:600] or None, "scope": {"kind": kind, "ref": ref},
             "created": now, "updated": now, "created_by": user, "updated_by": user}
    queries.append(entry)
    _write_saved(settings, domain, queries)
    return entry


def delete_saved(settings: Settings, domain: str, query_id: str) -> dict[str, Any]:
    catalog.load_domain(settings, domain)
    queries = _load_saved(settings, domain)
    keep = [q for q in queries if q.get("id") != query_id]
    if len(keep) == len(queries):
        raise catalog.NotFound(f"saved query {query_id} not found")
    _write_saved(settings, domain, keep)
    return {"deleted": query_id}


def rename_scope(settings: Settings, domain: str, kind: str, old: str, new: str) -> int:
    """Keep saved queries with their object or model when it is renamed (the SQL itself is not rewritten)."""
    queries = _load_saved(settings, domain)
    moved = 0
    for q in queries:
        if q.get("scope") == {"kind": kind, "ref": old}:
            q["scope"] = {"kind": kind, "ref": new}
            moved += 1
    if moved:
        _write_saved(settings, domain, queries)
    return moved
