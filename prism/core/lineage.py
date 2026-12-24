"""Column lineage of a domain (D101, D193): where every column comes from, and what uses it.

The graph is worked out from the published specs each time it is asked for, so it never differs from them. An object
spec already names the source of each column, so its lineage is exact. A model's lineage is read from its SQL, or step
by step, by `sql_lineage`. What cannot be followed is marked with a reason.

A table is `<domain>.<name>@<layer>`, and a column is that with `.<column>` behind it. The layers are source (the file,
table or topic), staging, datalake, base_copy (the 1:1 base table of an object), base, master and mart.
"""

from __future__ import annotations

import csv
import io
import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any

from pydantic import ValidationError

from prism.core import catalog, model_history, model_steps, modelling, sql_lineage, standard_columns, surrogate_keys
from prism.core.config import Settings
from prism.core.model_spec import ModelInput, ModelSpec, model_sql
from prism.core.register import _cell
from prism.core.spec import PARENT_KEY, Column, ObjectSpec
from prism.core.sql_lineage import CannotFollow, Relation, Traced

CONTRACT = "prism-lineage/v1"
LAYERS = ("source", "staging", "datalake", "base_copy", "base", "master", "mart")
OWN_LAYERS = ("source", "staging")  # only one object reads these, so the map of the domain leaves them out
CSV_COLUMNS = ("source_table", "source_column", "source_layer", "target_table", "target_column", "target_layer", "kind",
               "made_by")
WRITTEN = {"key_hash": "One value made from the key columns.",
           "record_hash": "One value made from the row's own columns. PRISM compares it to find changed rows.",
           "created_ts": "When this key was first written, in UTC.",
           "updated_ts": "When this row was last written, in UTC."}

BUILD = {"domain", "model", "layer", "inputs", "build", "key"}  # the parts of a model spec that decide its lineage

Node = tuple[str, str]  # table id, column


@dataclass(frozen=True)
class Edge:
    source: Node
    target: Node
    kind: str  # copy, rename, cast, transform, aggregate or system


@dataclass(frozen=True)
class RowRule:
    """A column that decides which rows a table has, or how they are put together."""

    source: Node
    table: str
    kind: str  # filter, join_key, group_by or order
    condition: str


@dataclass
class Graph:
    domain: str
    tables: dict[str, dict[str, Any]] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    rules: list[RowRule] = field(default_factory=list)
    links: dict[tuple[str, str], None] = field(default_factory=dict)  # (table read, table), also when SQL is not followed

    def index(self) -> "Graph":
        self.into: dict[Node, list[Edge]] = {}
        self.out: dict[Node, list[Edge]] = {}
        self.decided_by: dict[str, list[RowRule]] = {}
        self.decides: dict[Node, list[RowRule]] = {}
        for e in self.edges:
            self.into.setdefault(e.target, []).append(e)
            self.out.setdefault(e.source, []).append(e)
        for r in self.rules:
            self.decided_by.setdefault(r.table, []).append(r)
            self.decides.setdefault(r.source, []).append(r)
        return self


def table_id(domain: str, name: str, layer: str) -> str:
    return f"{domain}.{name}@{layer}"


def _column(name: str, type_: str | None, description: str | None = None, *, system: bool = False,
            classification: str | None = None, made_by: Iterable[tuple[str, str]] = (), unknown: str | None = None
            ) -> dict[str, Any]:
    return {"name": name, "type": type_, "description": description, "system": system, "classification": classification,
            "made_by": [{"step": step, "sql": sql} for step, sql in made_by], "unknown": unknown}


# Objects: from the spec -------------------------------------------------------------------------------------------

def _source_name(spec: ObjectSpec) -> str:
    src = spec.source
    if src.connector == "jdbc":
        return f"{src.source_schema}.{src.source_table}"
    if src.connector == "kafka":
        return src.topic
    if src.connector == "salesforce":
        return src.sobject
    return src.request.path if src.connector == "rest_api" else src.file_pattern


def _sent_as_text(spec: ObjectSpec) -> bool:
    """Whether the source sends text, so that a typed column is a change of type. A database has its own types."""
    src = spec.source
    return src.connector in ("file_csv", "file_json", "rest_api") or (src.connector == "cdc" and not src.reads_parquet)


def _item_source(path: str, source: str) -> str:
    """A child column's path from the top of the record: $.lines and $.amount give $.lines[].amount."""
    return f"{path}[]{source[1:]}" if source.startswith("$") else f"{path}[] {source}"


@lru_cache(maxsize=2048)
def _object_part(spec_json: str, names: tuple[tuple[str, str], ...]) -> tuple[list[dict[str, Any]], list[Edge]]:
    """The tables and edges of one object. `names`: the standard columns' names in this workspace."""
    from prism.connectors.file_csv.connector import hashed_columns
    from prism.core.appflow import deleted_column

    whole = ObjectSpec.model_validate_json(spec_json)
    called = dict(names)
    dom, src = whole.domain, whole.source
    tables: list[dict[str, Any]] = []
    edges: list[Edge] = []
    source_id = table_id(dom, whole.object, "source")
    source_columns: dict[str, dict[str, Any]] = {}

    def add(layer: str, spec: ObjectSpec, kind: str, columns: list[dict[str, Any]], name: str | None = None) -> str:
        tid = table_id(dom, spec.object, layer)
        tables.append({"id": tid, "name": name or spec.object, "layer": layer, "kind": kind, "object": whole.object,
                       "system": src.system, "status": "published", "description": spec.description, "problem": None,
                       "columns": columns})
        return tid

    def standard(layer: str, child: bool) -> list[standard_columns.StandardColumn]:
        keeps = whole.datalake.history == "scd2" if layer == "datalake" else whole.base.history == "scd2"
        return [c for c in standard_columns.in_layer(layer) if c.id != PARENT_KEY
                and (c.only is None or (c.only == "history" and keeps) or (c.only == "child" and child))]

    def described(cols: list[Column]) -> list[dict[str, Any]]:
        return [_column(c.name, c.type, c.description, system=c.name == PARENT_KEY, classification=c.classification)
                for c in cols]

    add("source", whole, "source", [], _source_name(whole))
    source_table = tables[0]
    children = {f"{whole.object}_{t.name}": t for t in whole.child_tables}
    for spec in (whole, *whole.child_specs()):
        child = children.get(spec.object)
        own = {c.name for c in child.columns} if child else set()

        def path_of(c: Column, child=child, own=own) -> str:
            """The column in the source. A child table's own columns are inside its list."""
            return _item_source(child.path, c.source) if child and c.name in own else c.source

        kind = "child_table" if child else "object"
        given = standard("staging", child is not None)
        staging = add("staging", spec, kind, described(spec.columns)
                      + [_column(called[c.id], c.type, c.meaning, system=True) for c in given])
        for c in spec.columns:
            if c.name == PARENT_KEY:
                edges += [Edge((source_id, whole.column(k).source), (staging, c.name), "system") for k in whole.key]
                continue
            path = path_of(c)
            source_columns.setdefault(path, _column(path, None, c.description, classification=c.classification))
            how = "cast" if _sent_as_text(whole) and c.type != "string" else "copy" if path == c.name else "rename"
            edges.append(Edge((source_id, path), (staging, c.name), how))
            if c.time_zone_from:
                zone = next(x for x in spec.columns if x.name == c.time_zone_from)
                edges.append(Edge((source_id, path_of(zone)), (staging, c.name), "transform"))
        hashed = hashed_columns(spec)
        made = {"record_hash": [c.name for c in spec.columns if c.name in hashed],
                "op_type": [x for x in (getattr(src, "op_column", None), deleted_column(spec)) if x]}
        have = {c.name for c in spec.columns}
        edges += [Edge((staging, x), (staging, called[i]), "system") for i, xs in made.items() for x in xs if x in have]

        lake = spec.in_datalake()
        given = standard("datalake", child is not None)
        datalake = add("datalake", spec, kind, described(lake.columns)
                       + [_column(called[c.id], c.type, c.meaning, system=True) for c in given])
        edges += [Edge((staging, c.name), (datalake, c.name), "system" if c.name == PARENT_KEY else "copy")
                  for c in lake.columns]
        dated = spec.datalake.effective_date_column if spec.datalake.effective_date == "column" else None
        made = {"key_hash": spec.key, "load_date": [called["load_timestamp"]],
                "effective_from": [dated] if dated else []}
        passed = {c.id for c in standard("staging", False)}
        for c in given:
            before = [called[c.id]] if c.id in passed else made.get(c.id, [])
            edges += [Edge((staging, x), (datalake, called[c.id]), "system") for x in before]

        if spec.base.enabled:  # only the object itself: a child table has no base copy
            given = standard("base", False)
            base = add("base_copy", spec, "base_copy", described(lake.columns)
                       + [_column(called[c.id], c.type, c.meaning, system=True) for c in given])
            edges += [Edge((datalake, c.name), (base, c.name), "copy") for c in lake.columns]
            there = {c.id for c in standard("datalake", False)}
            edges += [Edge((datalake, called[c.id]), (base, called[c.id]), "system") for c in given if c.id in there]
    source_table["columns"] = list(source_columns.values())
    return tables, edges


# Models: from their SQL -------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class _Input:
    """What a model input gives: its table, and its columns. No columns: PRISM cannot tell which ones it has."""

    table: str | None
    columns: tuple[str, ...]


@lru_cache(maxsize=2048)
def model_relation(build_json: str, inputs: tuple[tuple[str, tuple[str, ...]], ...], formulas: bool = False
                   ) -> tuple[Relation | None, str | None]:
    """A model's output over its inputs' columns, or why it cannot be followed. `build_json` has the BUILD parts of its
    spec."""
    spec = ModelSpec.model_validate_json(build_json)
    given = dict(inputs)
    known: dict[str, Relation] = {}
    try:
        for inp in spec.inputs:
            rel = sql_lineage.table(inp.alias, given[inp.alias], formulas) if given[inp.alias] else sql_lineage.not_known(
                f"PRISM does not know the columns of {inp.ref}")
            if inp.filter and inp.filter.strip():
                rel = sql_lineage.trace(f"SELECT * FROM {inp.alias} WHERE ({inp.filter})", {inp.alias: rel})
            known[inp.alias] = rel
        if spec.build.mode != "steps":
            return sql_lineage.trace(model_sql(spec), known), None
        used = model_steps.used_steps(spec)
        for st in spec.build.steps:
            if st.name in used:
                sql = model_steps.compile_step(st, lambda name: list(known[name].columns))
                known[st.name] = sql_lineage.trace(sql, known, st.name)
        return known[spec.build.output or ""], None
    except (CannotFollow, model_steps.StepError) as exc:
        return None, str(exc)
    except Exception as exc:  # noqa: BLE001 - odd SQL in one model must not stop the page or the spec editor
        logging.getLogger("prism").warning("lineage of model %s.%s failed: %s", spec.domain, spec.model, exc)
        return None, "PRISM cannot read this SQL, so it cannot show where its columns come from"


def as_it_runs(settings: Settings, spec: ModelSpec) -> str:
    """The BUILD parts of a model, for model_relation, with the SQL of its surrogate key and its links (D216), and the
    columns of its code lists (D218)."""
    try:
        spec = surrogate_keys.with_keys(settings, spec, trace=True)
    except (surrogate_keys.LinkError, ValidationError):  # the model page says what is wrong
        pass
    return spec.model_dump_json(include=BUILD)


def _add_model(settings: Settings, g: Graph, spec: ModelSpec, status: str, read: dict[str, _Input]) -> None:
    tid = table_id(g.domain, spec.model, spec.layer)
    build = as_it_runs(settings, spec)
    rel, problem = model_relation(build, tuple((a, i.columns) for a, i in read.items()))
    types = {c.name: c for c in spec.columns}
    mapped = {c.name: c.description for c in spec.build.mapping.columns} if spec.build.mapping else {}
    columns = []
    for name, t in (rel.columns if rel else dict.fromkeys(types, Traced(unknown=problem))).items():
        out = types.get(name)
        columns.append(_column(name, out.type if out else None, (out and out.description) or mapped.get(name),
                               made_by=t.made_by, unknown=t.unknown))
        for (alias, col), kind in t.sources.items():
            if read[alias].table:
                how = "rename" if kind == "copy" and col != name else kind
                g.edges.append(Edge((read[alias].table, col), (tid, name), how))
    for ((alias, col), kind), text in (rel.rows if rel else {}).items():
        if read[alias].table:
            g.rules.append(RowRule((read[alias].table, col), tid, kind, text))
    names = [c["name"] for c in columns]
    for name, kind, meaning in _written(settings, spec):
        if name not in names:
            columns.append(_column(name, kind, meaning, system=True))
            made = {"key_hash": [k for k in spec.key if k in names], "record_hash": names}.get(name, [])
            g.edges += [Edge((tid, x), (tid, name), "system") for x in made]
    g.links.update({(i.table, tid): None for i in read.values() if i.table})
    g.tables[tid] = {"id": tid, "name": spec.model, "layer": spec.layer, "kind": "model", "object": None, "system": None,
                     "status": status, "description": spec.description, "problem": problem, "columns": columns}


def _written(settings: Settings, spec: ModelSpec) -> list[tuple[str, str, str]]:
    """The columns a run adds to a model's table: name, type and meaning."""
    out = [(n, "timestamp" if n.endswith("_ts") else "string", meaning) for n, meaning in WRITTEN.items()
           if n != "record_hash" or spec.load is not None]
    if spec.keeps_history:
        out += [(settings.scd2(i), standard_columns.BY_ID[i].type, standard_columns.BY_ID[i].meaning) for i in model_history.IDS]
        if spec.surrogate_key:
            out.append((surrogate_keys.version_column(spec.surrogate_key), "bigint", "The number of this version of the row."))
    return out


# The graph --------------------------------------------------------------------------------------------------------

def graph(settings: Settings, domain: str) -> Graph:
    """Every published object and model of the domain. A model that was never published is there as a draft."""
    catalog.load_domain(settings, domain)
    names = tuple((c.id, standard_columns.name(settings, c)) for c in standard_columns.COLUMNS)
    g = Graph(domain)
    objects: dict[str, ObjectSpec] = {}
    for spec in catalog.live_specs(settings, domain):
        tables, edges = _object_part(spec.model_dump_json(), names)
        g.tables.update({t["id"]: t for t in tables})
        g.edges += edges
        objects.update({s.object: s for s in (spec, *spec.child_specs())})
    g.links.update({(e.source[0], e.target[0]): None for e in g.edges if e.source[0] != e.target[0]})
    models = published_or_draft(settings, domain)
    done: set[str] = set()

    def read(inp: ModelInput, on_way: tuple[str, ...]) -> _Input:
        if inp.kind == "object":
            spec = objects.get(inp.ref)
            if spec is None:
                return _Input(None, ())
            tid = table_id(domain, inp.ref, "datalake")
            if inp.read == "history":
                return _Input(tid, tuple(c["name"] for c in g.tables[tid]["columns"]))
            return _Input(tid, (*(c.name for c in spec.in_datalake().columns), settings.col("batch_id"),
                                settings.col("load_timestamp")))
        if inp.ref not in models or inp.ref in on_way:
            return _Input(None, ())
        add(inp.ref, on_way)
        table = g.tables[table_id(domain, inp.ref, models[inp.ref][0].layer)]
        whole = not table["problem"] or any(not c["system"] for c in table["columns"])
        # A plain read gives the latest rows without these
        history = () if inp.read == "history" else (*model_history.names(settings), surrogate_keys.version_column(models[inp.ref][0].surrogate_key or ""))
        return _Input(table["id"], tuple(c["name"] for c in table["columns"] if not (c["system"] and c["name"] in history))
                      if whole else ())

    def add(name: str, on_way: tuple[str, ...] = ()) -> None:
        if name not in done:
            spec, status = models[name]
            _add_model(settings, g, spec, status, {i.alias: read(i, (*on_way, name)) for i in spec.inputs})
            done.add(name)

    for name in models:
        add(name)
    return g.index()


def published_or_draft(settings: Settings, domain: str) -> dict[str, tuple[ModelSpec, str]]:
    """Each model of the domain with its status: the published one, or the draft when it was never published."""
    out = {}
    for name in modelling.model_names(settings, domain):
        try:
            try:
                out[name] = (modelling.load_model(settings, domain, name, prefer_draft=False)[0], "published")
            except catalog.NotFound:
                out[name] = (modelling.load_model(settings, domain, name)[0], "draft")
        except Exception as exc:  # noqa: BLE001 - one unreadable model must not fail the page (D72)
            logging.getLogger("prism").warning("model %s.%s is not in the lineage: %s", domain, name, exc)
    return out


# What the page shows ----------------------------------------------------------------------------------------------

def _brief(t: dict[str, Any]) -> dict[str, Any]:
    return {**{k: v for k, v in t.items() if k != "columns"},
            "column_count": sum(not c["system"] for c in t["columns"])}


def table_order(t: dict[str, Any]) -> tuple[int, str, str]:
    return LAYERS.index(t["layer"]), t["system"] or "", t["name"]


def _reach(start: Iterable[Any], step: Callable[[Any], Iterable[Any]]) -> dict[Any, None]:
    """Everything reached from `start`, itself included, nearest first."""
    seen = dict.fromkeys(start)
    todo = list(seen)
    for x in todo:
        for y in step(x):
            if y not in seen:
                seen[y] = None
                todo.append(y)
    return seen


def _map(g: Graph, ids: Iterable[str]) -> dict[str, Any]:
    ids = set(ids)
    return {"tables": [_brief(t) for t in sorted((g.tables[i] for i in ids), key=table_order)],
            "links": [{"source": a, "target": b} for a, b in g.links if a in ids and b in ids]}


def overview(settings: Settings, domain: str) -> dict[str, Any]:
    """The map of the domain: its datalake tables and models, and which reads which."""
    g = graph(settings, domain)
    seen = _map(g, (i for i, t in g.tables.items() if t["layer"] not in OWN_LAYERS))
    for t in seen["tables"]:  # the names, so that the page can search them
        t["columns"] = [c["name"] for c in g.tables[t["id"]]["columns"] if not c["system"]]
    return {"domain": domain, **seen}


def _found(g: Graph, table: str, column: str | None = None) -> dict[str, Any]:
    t = g.tables.get(table)
    if t is None:
        raise catalog.NotFound(f"PRISM has no published table {table} in {g.domain}")
    if column is not None and all(c["name"] != column for c in t["columns"]):
        raise catalog.NotFound(f"The table {table} has no column {column}")
    return t


def _end(node: Node, kind: str) -> dict[str, str]:
    return {"table": node[0], "column": node[1], "kind": kind}


def _rule(r: RowRule) -> dict[str, str]:
    return {**_end(r.source, r.kind), "target": r.table, "condition": r.condition}


def table_view(settings: Settings, domain: str, table: str) -> dict[str, Any]:
    """One table: the tables before and after it, and for each column where it comes from and what uses it."""
    g = graph(settings, domain)
    t = _found(g, table)
    before = _reach([table], lambda x: [a for a, b in g.links if b == x])
    after = _reach([table], lambda x: [b for a, b in g.links if a == x])
    columns = []
    for c in t["columns"]:
        node = (table, c["name"])
        columns.append({**c, "from": [_end(e.source, e.kind) for e in g.into.get(node, [])],
                        "used_by": [_end(e.target, e.kind) for e in g.out.get(node, []) if e.target[0] != table],
                        "decides": [_rule(r) for r in g.decides.get(node, [])]})
    return {"table": _brief(t), "columns": columns, "rules": [_rule(r) for r in g.decided_by.get(table, [])],
            "map": _map(g, [*before, *after])}


def column_view(settings: Settings, domain: str, table: str, column: str) -> dict[str, Any]:
    """One column, followed back to its source and forward to every table that gets its value."""
    g = graph(settings, domain)
    _found(g, table, column)
    start = (table, column)
    before = _reach([start], lambda n: [e.source for e in g.into.get(n, [])])
    after = _after(g, [start])
    nodes = {**before, **after}
    ids = {n[0] for n in nodes}
    tables = [{**_brief(t), "columns": [c for c in t["columns"] if (t["id"], c["name"]) in nodes]}
              for t in sorted((g.tables[i] for i in ids), key=table_order)]
    edges = {e: None for side, by in ((before, g.into), (after, g.out)) for n in side for e in by.get(n, [])
             if e.source in side and e.target in side}
    return {"table": table, "column": column, "tables": tables,
            "edges": [{"source": _end(e.source, e.kind), "target": _end(e.target, e.kind), "kind": e.kind} for e in edges],
            "decides": [_rule(r) for n in after for r in g.decides.get(n, [])]}


def _after(g: Graph, start: Iterable[Node]) -> dict[Node, None]:
    """The columns that get a value from `start`. The columns PRISM adds, such as record_hash, are left out."""
    return _reach(start, lambda n: [e.target for e in g.out.get(n, []) if e.kind != "system"])


# What a change to a spec reaches ----------------------------------------------------------------------------------

def _gone_columns(old: ObjectSpec, new: ObjectSpec) -> list[dict[str, Any]]:
    """Datalake columns a new version of the spec takes away, renames or gives another type."""
    after = {t.object: t for t in (new.in_datalake(), *(c.in_datalake() for c in new.child_specs()))}
    out = []
    for table in (old.in_datalake(), *(c.in_datalake() for c in old.child_specs())):
        now = {c.name: c for c in after[table.object].columns} if table.object in after else {}
        had = {c.name for c in table.columns}
        moved = {(c.source, c.pick): c.name for c in now.values() if c.name not in had}
        for c in table.columns:
            if c.name == PARENT_KEY:
                continue
            if c.name not in now:
                to = moved.get((c.source, c.pick))
                out.append({"table": table.object, "column": c.name, "change": "renamed" if to else "removed", "to": to})
            elif now[c.name].type != c.type:
                out.append({"table": table.object, "column": c.name, "change": "type", "to": now[c.name].type})
    return out


def impact(settings: Settings, old: ObjectSpec, new: ObjectSpec) -> list[dict[str, Any]]:
    """The models that use a column this change takes away, renames or gives another type: with the columns they make
    from it, and whether it decides their rows. `unclear` are models that read the table with SQL PRISM cannot follow."""
    changes = _gone_columns(old, new)
    if not changes:
        return []
    g = graph(settings, old.domain)
    out = []
    for ch in changes:
        tid = table_id(old.domain, ch["table"], "datalake")
        reached = _after(g, [(tid, ch["column"])])
        made: dict[str, list[str]] = {}
        for t, c in reached:
            if g.tables[t]["kind"] == "model":
                made.setdefault(t, []).append(c)
        rows: dict[str, list[str]] = {}
        for n in reached:
            for r in g.decides.get(n, []):
                rows.setdefault(r.table, []).append(r.kind)
        models = [{"model": g.tables[t]["name"], "layer": g.tables[t]["layer"], "status": g.tables[t]["status"],
                   "columns": made.get(t, []), "rows": list(dict.fromkeys(rows.get(t, [])))}
                  for t in sorted({*made, *rows}, key=lambda t: table_order(g.tables[t]))]
        unclear = sorted(g.tables[b]["name"] for a, b in g.links if a == tid and g.tables[b]["problem"])
        if models or unclear:
            out.append({**ch, "models": models, "unclear": unclear})
    return out


# Export -----------------------------------------------------------------------------------------------------------

def export(settings: Settings, domain: str, fmt: str) -> str:
    """The lineage for another tool: `json` has everything (contract prism-lineage/v1), `csv` one line for each pair of
    columns."""
    g = graph(settings, domain)
    if fmt == "json":
        return json.dumps({"contract": CONTRACT, "domain": domain,
                           "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           "tables": sorted(g.tables.values(), key=table_order),
                           "columns": [{"source": _name(e.source), "target": _name(e.target), "kind": e.kind}
                                       for e in g.edges],
                           "rows": [{"source": _name(r.source), "target": r.table, "kind": r.kind,
                                     "condition": r.condition} for r in g.rules]}, indent=2, ensure_ascii=False) + "\n"
    if fmt != "csv":
        raise ValueError(f"{fmt!r} is not an export format. Use csv or json")
    made = {(i, c["name"]): [m["sql"] for m in c["made_by"]] for i, t in g.tables.items() for c in t["columns"]}
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for e in g.edges:
        a, b = g.tables[e.source[0]], g.tables[e.target[0]]
        writer.writerow(_cell(v) for v in (a["name"], e.source[1], a["layer"], b["name"], e.target[1], b["layer"], e.kind,
                                           made[e.target]))
    return out.getvalue()


def _name(node: Node) -> str:
    return f"{node[0]}.{node[1]}"
