"""Live marts (D211): a small mart that works out another model again from the newest rows (docs/live-mart.md).

An input with `read: live` names a model. PRISM puts the SQL of that model inside the SQL of the mart, down to the objects,
so a run reads only the loaded rows and waits for no other model. The logic stays in the model that is followed. All rows
are built again in each run, so a late, changed or deleted row is right in the next one.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any, NamedTuple

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

from prism.core import catalog, freshness, model_steps, waiting
from prism.core.config import Settings
from prism.core.model_spec import Build, ModelInput, ModelSpec, _line_sql, model_sql, reads_live
from prism.core.pipeline import SUCCEEDED, WAITING
from prism.core.spec import _check_snake

_log = logging.getLogger("prism")
MANY_VALUES = 10  # a live mart is for a few values; the register flags more
ALIAS = "m"  # the followed model in the SQL of a new live mart
NUMBERS = ("decimal", "double", "int", "bigint")
_one_run = threading.Lock()  # live marts run one after another, so an older run never writes last


# One SQL down to the objects ------------------------------------------------------------------------------------------

def followed(settings: Settings, domain: str, ref: str) -> ModelSpec:
    """The model behind a live input: the published one, so a draft of it changes no live number."""
    from prism.core import modelling  # it imports this module

    try:
        return modelling.load_model(settings, domain, ref, prefer_draft=False)[0]
    except catalog.NotFound:  # only a draft so far
        return modelling.load_model(settings, domain, ref)[0]


class Expanded(NamedTuple):
    spec: ModelSpec  # the mart as it runs
    given: str  # the WITH part that gives its live inputs ("" when it has none)
    repeats: dict[str, str]  # a model behind it -> the SQL that counts the keys which it gives more than once


def expanded(settings: Settings, spec: ModelSpec) -> ModelSpec:
    """The mart as it runs: one SQL, in which each live input is the SQL of its model. The model itself when it has none."""
    return expand(settings, spec).spec


def expand(settings: Settings, spec: ModelSpec) -> Expanded:
    """The model as it runs, also with the SQL of its surrogate key and its links (D216)."""
    from prism.core import modelling

    spec = modelling.with_keys(settings, spec)
    repeats: dict[str, str] = {}
    if not reads_live(spec):
        return Expanded(spec, "", repeats)
    names = {i.alias for i in spec.inputs}
    inputs: list[ModelInput] = []
    parts: list[str] = []
    for inp in spec.inputs:
        if inp.read == "live" and inp.kind == "model":
            sql = _inside(settings, spec.domain, inp.ref, inp.alias, inputs, parts, names, (spec.model,), repeats)
            parts.append(_part(inp.alias, sql, inp.filter))
        else:
            inputs.append(inp)
    if not parts:  # it reads only objects live, and the engine gives their rows
        return Expanded(spec, "", repeats)
    given = "WITH " + ",\n".join(parts)
    sql = f"{given}\nSELECT * FROM (\n{model_sql(spec)}\n) AS __mart"
    return Expanded(spec.model_copy(update={"inputs": inputs, "build": Build(mode="sql", sql=sql)}), given, repeats)


def _part(name: str, sql: str, where: str | None) -> str:
    kept = f"\nWHERE ({where})" if where and where.strip() else ""
    return f"{name} AS (\nSELECT * FROM (\n{sql}\n) AS __live{kept}\n)"


def _inside(settings: Settings, domain: str, ref: str, prefix: str, inputs: list[ModelInput], parts: list[str], names: set[str],
            on_way: tuple[str, ...], repeats: dict[str, str]) -> str:
    """The SQL of one model, with a name of its own for each input. Objects are added to `inputs`, and the models that it
    reads to `parts`."""
    from prism.core import modelling

    if ref in on_way or len(on_way) > modelling.MAX_DEPTH:
        raise modelling.ModelError(f"PRISM cannot read {ref} live. The models read each other in a circle, or more than "
                                   f"{modelling.MAX_DEPTH} stand behind each other: {' > '.join((*on_way, ref))}.")
    spec = followed(settings, domain, ref)
    if why := _why_not(settings, spec):
        raise modelling.ModelError(f"PRISM cannot read {ref} live. {why}")
    text, problem = modelling._planned(settings, spec, live=True)  # noqa: SLF001
    if problem and modelling._planned(settings, spec)[1] is None:  # noqa: SLF001
        raise modelling.ModelError(f"PRISM cannot read {ref} live. It uses a column that only the saved table of its input "
                                   f"has: {problem}")
    if problem:
        raise modelling.ModelError(f"PRISM cannot read {ref} live. It does not build: {problem}")
    renamed = {}
    for i in spec.inputs:
        renamed[i.alias] = name = _new_name(f"{prefix}__{i.alias}", names, text)
        where = _with_values(spec, i.filter) if i.filter and i.filter.strip() else None
        if i.kind == "object":
            inputs.append(ModelInput(ref=i.ref, alias=name, read="live", filter=where))
        else:
            sql = _inside(settings, domain, i.ref, name, inputs, parts, names, (*on_way, ref), repeats)
            parts.append(_part(name, sql, where))
    sql = _with_values(spec, _with_names(ref, text, renamed))
    # Its table has one row for each key, or no new rows at all when its own test finds a repeated key.
    if spec.load is not None or "key_unique" in spec.tests.generated:
        before = "WITH " + ",\n".join(parts) + "\n" if parts else ""
        # With a load block, a blank key and an empty text are the same key (row_hash.key_hash).
        key = ", ".join(_quoted(k) if spec.load is None else f"COALESCE(CAST({_quoted(k)} AS VARCHAR), '')" for k in spec.key)
        repeats[ref] = (f"{before}SELECT COUNT(*) AS n FROM (\nSELECT 1 AS one FROM (\n{sql}\n) AS __live\nGROUP BY {key}\n"
                        "HAVING COUNT(*) > 1\n) AS __keys")
    return sql


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def key_tests(repeats: dict[str, str], params: dict[str, tuple[str, Any]], count: Callable[[str], int]) -> list[dict[str, Any]]:
    """Each model behind a live mart gives a key only once. `params`: the type and value of each one, `count`: runs the SQL."""
    out = []
    for ref, sql in repeats.items():
        n = count(model_steps.with_values(sql, params))
        out.append({"name": f"{ref}_key_unique", "follows": ref, "kind": "generated", "status": "failed" if n else "passed", "failed_rows": n,
                    "samples": [], "message": f"{ref} gives {n} {'key' if n == 1 else 'keys'} more than once, and its table can have only one row for "
                    f"each key. Correct {ref}" if n else f"{ref} gives each key only once"})
    return out


def _why_not(settings: Settings, spec: ModelSpec) -> str | None:
    """Why the SQL of this model does not give the rows of its table."""
    from prism.core import day_check_models  # it imports modelling, which imports this module

    if spec.load is not None and spec.load.pattern == "append":
        return "It adds rows on each run, so its SQL gives only the rows of one run."
    if spec.build.mode == "steps" and (athena := [st.name for st in spec.build.steps if st.compute == "athena"]):
        return f"It runs a step in Athena ({', '.join(athena)}), and a live mart has only one SQL."
    for i in spec.inputs:
        if i.read == "history":
            return f"It reads every version of {i.ref}, which takes too long for a live mart."
        if i.read == "changes":
            return f"It reads only changed rows of {i.ref}, and a live mart builds all its rows."
    empty = [p.name for p in spec.params if p.default is None and p.name in _params_used(spec)]
    if empty:
        return f"Its parameter {', '.join(empty)} has no default value, and a live mart cannot ask for one."
    if day_check_models._keeps_other_rows(day_check_models._Facts(settings, published=True), spec):  # noqa: SLF001
        return "Its table keeps the rows of earlier runs, and its SQL gives only the rows of one run."
    return None


def _params_used(spec: ModelSpec) -> set[str]:
    from prism.core import day_check_models

    texts = day_check_models._texts(spec.build.model_dump(exclude_none=True))  # noqa: SLF001
    return {*model_steps.params_used(" ".join(texts)), *(p for i in spec.inputs for p in model_steps.params_used(i.filter or ""))}


def _new_name(wanted: str, names: set[str], text: str) -> str:
    """A name that no other input has, and that the SQL it goes into does not use."""
    words, name, n = set(re.findall(r"\w+", text.lower())), wanted, 2
    while name in names or name in words:
        name, n = f"{wanted}{n}", n + 1
    names.add(name)
    return name


def _with_names(ref: str, text: str, renamed: dict[str, str]) -> str:
    """The SQL with other names for its inputs. The old name stays as the alias, so the columns are found as before. A CTE
    with the name of an input is not the input."""
    from prism.core import modelling

    tree = sqlglot.parse_one(model_steps.to_duckdb_params(text), read="duckdb")  # as long as `text`, so places are the same
    wanted = [t for t in tree.find_all(exp.Table) if t.name.lower() in renamed and not t.db]
    is_input = {id(t): t.name.lower() not in {n.lower() for n in scope.cte_sources}
                for scope in traverse_scope(tree) for t in scope.tables}
    for t in sorted(wanted, key=lambda t: t.this.meta.get("start", -1), reverse=True):
        start, end = t.this.meta.get("start", -1), t.this.meta.get("end", -2) + 1
        if id(t) not in is_input or text[start:end].strip('"').lower() != t.name.lower():
            raise modelling.ModelError(f"PRISM cannot read {ref} live. It does not find where its SQL reads {t.name}.")
        if is_input[id(t)]:
            old = t.name.lower()
            text = text[:start] + renamed[old] + ("" if t.alias else f" AS {old}") + text[end:]
    return text


def _with_values(spec: ModelSpec, text: str) -> str:
    """The SQL with the default values of the model's own parameters. The built-in ones are those of the mart's run."""
    return model_steps.with_values(text, {p.name: (p.type, p.default) for p in spec.params})


def sources(settings: Settings, spec: ModelSpec, own: bool = True) -> list[str]:
    """The objects that a run of a live mart reads: behind its live inputs, through every model in between, and with `own`
    also the ones that it names itself."""
    return _behind(settings, spec, own)[0]


def models(settings: Settings, spec: ModelSpec) -> list[str]:
    """Every model whose SQL goes into a live mart, also the ones behind another."""
    return _behind(settings, spec, own=False)[1]


def _behind(settings: Settings, spec: ModelSpec, own: bool) -> tuple[list[str], list[str]]:
    objects: list[str] = []
    others: list[str] = []

    def read(model: ModelSpec, inputs: Iterable[ModelInput], on_way: tuple[str, ...]) -> None:
        for i in inputs:
            if i.kind == "object":
                objects.append(i.ref)
            elif i.ref not in on_way:
                others.append(i.ref)
                inner = followed(settings, model.domain, i.ref)
                read(inner, inner.inputs, (*on_way, i.ref))

    read(spec, [i for i in spec.inputs if i.read == "live" or own and i.kind == "object"], (spec.model,))
    return list(dict.fromkeys(objects)), list(dict.fromkeys(others))


def business_date(settings: Settings, spec: ModelSpec) -> str | None:
    """The date that a run is for when nobody gives one: the newest one that an object behind the mart was loaded for. So a
    load after midnight, or of an old day, gives the numbers of the newest day."""
    from prism.core import day_check_models

    return day_check_models._loaded_for(settings, spec, published=True)  # noqa: SLF001


# What the page says ---------------------------------------------------------------------------------------------------

def read_up_to(settings: Settings, spec: ModelSpec, engine: str) -> dict[str, Any]:
    """For the record of a run that starts now: the time of the newest rows of each object behind the mart, and how many of its
    rows wait in staging. Rows that waited count from the time they came to staging."""
    found = []
    for ref in sources(settings, spec):
        owner = catalog.load_object(settings, spec.domain, catalog.table_owner(settings, spec.domain, ref))
        loads = [r for r in catalog.runs_for(settings, owner)
                 if "datalake" in (r.get("rows") or {}) or r.get("staged") or r.get("status") == WAITING]
        mine = [r for r in loads if str(r.get("engine") or "local").startswith(engine)]
        # An object that only the other engine loaded is read there.
        found.append({"ref": ref, "loaded": max((r.get("staged") or r["finished"] for r in mine or loads), default=None),
                      "waiting": sum(b["rows"] for b in waiting.batches(settings, owner, catalog.ENGINE_NAMES[engine]))})
    return {"data_up_to": max((s["loaded"] for s in found if s["loaded"]), default=None), "sources": found}


def about(settings: Settings, spec: ModelSpec, runs: list[dict[str, Any]]) -> dict[str, Any]:
    """What the page of a live mart says: the model it follows, how new its rows are, and what needs a look."""
    wrote = next((r for r in runs if r.get("status") == "passed" and r.get("live")), None)
    follows = []
    for i in spec.inputs:
        if i.read == "live" and i.kind == "model":
            try:
                follows.append({"model": i.ref, "layer": followed(settings, spec.domain, i.ref).layer})
            except catalog.NotFound:  # it was deleted, and the build error says so
                follows.append({"model": i.ref, "layer": None})
    return {"follows": follows, "datalake_only": _datalake_only(settings, spec), "after_load": spec.load is not None and spec.load.run_after_load,
            **((wrote or {}).get("live") or {"data_up_to": None, "sources": []}),
            "slow": _slow(settings, spec, wrote) if wrote else None}


def _datalake_only(settings: Settings, spec: ModelSpec) -> list[str]:
    """The objects behind the mart whose rows cannot wait in staging (D212)."""
    try:
        return [ref for ref in sources(settings, spec) if waiting.why_not(
            catalog.load_object(settings, spec.domain, catalog.table_owner(settings, spec.domain, ref)))]
    except catalog.NotFound:  # one was deleted, and the build error says so
        return []


def _slow(settings: Settings, spec: ModelSpec, run: dict[str, Any]) -> str | None:
    every = freshness.effective(settings, spec.freshness_tier, spec.refresh)["every"]
    took = (datetime.fromisoformat(run["finished"]) - datetime.fromisoformat(run["started"])).total_seconds() / 60
    if every is None or took <= freshness.minutes(every):
        return None
    return (f"The last run took {round(took)} minutes, and new numbers are expected every {every}. Choose fewer values, or a "
            "simpler model to follow.")


# After a load ---------------------------------------------------------------------------------------------------------

def after_loads(settings: Settings, domain: str, loads: dict[str, list[dict[str, Any]]], engine: str | None
                ) -> list[dict[str, Any]]:
    """Run each published live mart that asks for it, when one of these loads brought rows to an object behind it. `loads`: the
    results by object. The loads are finished, and nothing here can make them fail."""
    loaded = {name for name, results in loads.items() if any(r.get("status") in (SUCCEEDED, WAITING) for r in results)}
    if not loaded:
        return []
    from prism.core import modelling

    out = []
    for name in _names(settings, domain):
        behind = _waits_for(settings, domain, name)
        first = next((n for n in loads if n in loaded and n in behind), None)
        if first is None:
            continue
        try:
            with _one_run:
                done = modelling.run_model(settings, domain, name, engine=engine, published=True,
                                           started_by=f"load of {first}")
        except Exception:  # noqa: BLE001 - see above
            _log.exception("live mart %s.%s after a load of %s", domain, name, first)
            done = {"status": "failed", "message": "PRISM could not start this run. See App logs for the error."}
        out.append({"model": name, "status": done["status"], "message": done["message"]})
    return out


def readers(settings: Settings, domain: str, *, obj: str | None = None, model: str | None = None) -> list[str]:
    """The published live marts that read an object live or follow a model, also through other models."""
    from prism.core import modelling

    out = []
    for name in _names(settings, domain):
        try:
            spec, _ = modelling.load_model(settings, domain, name, prefer_draft=False)
            if not reads_live(spec):
                continue
            objects, others = _behind(settings, spec, own=False)
            if model in others or obj in {catalog.table_owner(settings, domain, r) for r in objects}:
                out.append(name)
        except catalog.NotFound:  # only a draft, or a model behind it is gone
            continue
        except Exception as exc:  # noqa: BLE001 - one model that cannot be read must not hide the others
            _log.warning("model %s.%s cannot be read, so PRISM does not know if it is a live mart: %s", domain, name, exc)
    return out


def _names(settings: Settings, domain: str) -> list[str]:
    from prism.core import modelling

    try:
        return modelling.model_names(settings, domain)
    except Exception:  # noqa: BLE001 - a load never fails here
        _log.exception("the models of %s after a load", domain)
        return []


def _waits_for(settings: Settings, domain: str, name: str) -> set[str]:
    """The objects whose load starts this model: none when it is not a published live mart that asks for it."""
    from prism.core import modelling

    try:
        try:
            spec, _ = modelling.load_model(settings, domain, name, prefer_draft=False)
        except catalog.NotFound:  # only a draft
            return set()
        if spec.load is None or not spec.load.run_after_load:
            return set()
        return {catalog.table_owner(settings, domain, ref) for ref in sources(settings, spec)}
    except Exception as exc:  # noqa: BLE001 - one model that cannot be read must not stop the others
        _log.warning("model %s.%s does not run after a load: %s", domain, name, exc)
        return set()


# Make a live mart -----------------------------------------------------------------------------------------------------

def make(settings: Settings, domain: str, model: str, *, values: list[str], key: list[str] | None = None,
         where: str | None = None, name: str | None = None) -> dict[str, Any]:
    """Save the draft of a live mart with a few values of a published master or mart. Without all the key columns of that
    model, the values are added up. The end of day check gets a line for each value. Raises ModelError."""
    from prism.core import modelling

    def stop(why: str) -> None:
        raise modelling.ModelError(why)

    try:
        spec, _ = modelling.load_model(settings, domain, model, prefer_draft=False)
    except catalog.NotFound:
        modelling.load_model(settings, domain, model)  # a wrong name stays "not found"
        stop(f"A live mart follows a published model. Publish {model} first")
    if spec.layer not in ("master", "mart"):
        stop(f"A live mart follows a master or a mart, and {model} is a {spec.layer} table")
    types = {c.name: c.type for c in spec.columns or modelling.target_columns(settings, spec)}
    key = list(dict.fromkeys(spec.key if key is None else key))
    values = list(dict.fromkeys(values))
    name = (name or "").strip() or f"{model}_live"
    if not values:
        stop("Choose at least one value")
    if not key:
        stop("Choose at least one column that names a row")
    if unknown := [c for c in (*key, *values) if c not in types]:
        stop(f"{model} has no column {', '.join(unknown)}")
    if both := [c for c in values if c in key]:
        stop(f"{', '.join(both)} cannot be both a key and a value")
    try:
        _check_snake(name, "The name of the live mart")
        where = _line_sql(where, "the filter", False) if where and where.strip() else None
    except ValueError as exc:
        stop(str(exc))
    if name in modelling.model_names(settings, domain):
        stop(f"There is already a model with the name {name}. Give another name")
    added_up = not set(spec.key) <= set(key)
    texts = [v for v in values if not types[v].startswith(NUMBERS)]
    if added_up and texts:
        stop(f"One row now stands for many rows of {model}, and {', '.join(texts)} cannot be added up. Choose all its key "
             f"columns ({', '.join(spec.key)}), or leave the column out")
    data = {
        "domain": domain, "model": name, "layer": "mart", "owner": spec.owner, "freshness_tier": "near_real_time",
        "description": f"The newest numbers of {model}. Each run works them out again from the loaded rows.",
        "inputs": [{"ref": model, "alias": ALIAS, "kind": "model", "read": "live", "filter": where}],
        "build": {"mode": "sql", "sql": _mart_sql(settings, types, key, values, added_up)}, "key": key,
        "load": {"pattern": "merge", "delete_missing": True, "when_no_rows": "succeed_empty", "run_after_load": True},
        "day_check": {"lines": [_line(v, types[v]) for v in values]}}
    modelling.target_columns(settings, ModelSpec.model_validate(data))  # a filter with a wrong column shows here
    return modelling.save_model(settings, domain, data)


def _mart_sql(settings: Settings, types: dict[str, str], key: list[str], values: list[str], added_up: bool) -> str:
    day = settings.col("etl_business_date")
    out = [f"{ALIAS}.{k}" for k in key]
    for v in values:
        total = f"SUM({ALIAS}.{v})"
        if types[v] in ("int", "bigint"):
            total = f"CAST({total} AS BIGINT)"
        out.append(f"{total} AS {v}" if added_up else f"{ALIAS}.{v}")
    if day not in (*key, *values):  # every row carries it
        out.append(f"CAST(:business_date AS DATE) AS {day}" if day not in types else
                   f"MAX({ALIAS}.{day}) AS {day}" if added_up else f"{ALIAS}.{day}")
    group = "\nGROUP BY " + ", ".join(f"{ALIAS}.{k}" for k in key) if added_up else ""
    return "SELECT\n  " + ",\n  ".join(out) + f"\nFROM {ALIAS}{group}"


def _line(column: str, kind: str) -> dict[str, str]:
    """The total of a number. A text or a time has no total, so its number of different values is compared."""
    value = f"SUM({column})" if kind.startswith(NUMBERS) else f"COUNT(DISTINCT {column})"
    return {"name": column, "input": ALIAS, "input_value": value, "table_value": value}


def value_columns(settings: Settings, spec: ModelSpec) -> list[str]:
    return [c.name for c in spec.columns if c.name not in (*spec.key, settings.col("etl_business_date"))]
