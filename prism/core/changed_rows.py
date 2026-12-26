"""Build only the output rows that changed inputs touch (D192): the plan, and what a run decides from it.

For a model with `load.rebuild: changed`, a run reads the change list of each input (D187) from the place where the last
run stopped, works out the touched keys, builds those rows only, and merges them. The place is saved on the model table,
in the same save as the rows, so the two never differ. Whenever PRISM is not sure, all rows are built and the run says
why.

This module holds what does not depend on an engine. All its SQL is written once, for DuckDB, and Spark gets it through
sqlglot (D66): the local engine, the check and the job config use the same text.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol

from prism.core import change_list, freshness, model_steps, sql_reach
from prism.core.config import Settings
from prism.core.model_spec import FULL_EVERY, ModelSpec

_log = logging.getLogger("prism")

LIMIT = 0.1  # of the table's rows: when more are touched, building all rows is as quick
FEW_ROWS = 1000  # a build of this few rows is always quick, whatever share of the table it is
BUILT, OLD = "__prism_built", "__prism_old"

Frame = Any  # an Arrow table, or a Spark DataFrame
RunSql = Callable[[str, Mapping[str, Frame]], Frame]  # SQL (DuckDB) over named frames


class CannotRebuild(ValueError):
    """The model asks for only its changed rows, and its SQL or its settings do not allow it."""


@dataclass
class InputPlan:
    alias: str
    ref: str
    on_change: str  # touched | all | ignore
    touches: str | None = None  # SQL that gives key columns; the alias stands for the changed rows
    columns: list[str] = field(default_factory=list)  # the key columns it gives
    filters: dict[str, str | None] = field(default_factory=dict)  # set of touched keys -> condition; None: read in full
    why_full: str = ""


@dataclass
class Plan:
    """Worked out from the spec alone. A set is a table of touched keys, shared by the inputs that give the same
    key columns."""

    inputs: list[InputPlan]
    sets: dict[str, list[str]]  # name -> aliases that fill it
    rows: dict[str, str]  # name -> the condition an output row meets when its key is in the set
    params: list[str]  # parameters that can change the rows

    def input(self, alias: str) -> InputPlan:
        return next(i for i in self.inputs if i.alias == alias)

    def ignored(self) -> list[str]:
        return [i.alias for i in self.inputs if i.on_change == "ignore"]


# The plan ---------------------------------------------------------------------------------------------------------

def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _is_text(sql_type: str) -> bool:
    return sql_type.upper().startswith(("VARCHAR", "TEXT", "STRING", "CHAR"))


def _equal(left: str, right: str, left_type: str, right_type: str) -> str:
    """Two key values are the same, as the key hash sees them: a blank equals a blank, and '' is a blank too (D18)."""
    a, b = _is_text(left_type), _is_text(right_type)
    if a and b:
        return f"COALESCE({left}, '') = COALESCE({right}, '')"
    if a != b:  # text against a number or a date: a text that is no such value matches a blank, which is safe
        left = f"TRY_CAST({left} AS {right_type})" if a else left
        right = f"TRY_CAST({right} AS {left_type})" if b else right
    return f"{left} IS NOT DISTINCT FROM {right}"


def _in_set(name: str, pairs: Iterable[tuple[str, str, str, str]]) -> str:
    """Row `i` has its key in a set. pairs: column of the row, its type, key column in the set, its type."""
    same = " AND ".join(_equal(f"i.{q(c)}", f"t.{q(k)}", ct, kt) for c, ct, k, kt in pairs)
    return f"EXISTS (SELECT 1 FROM {name} AS t WHERE {same})"


def touches_sql(alias: str, touches: dict[str, str] | str) -> str:
    if isinstance(touches, str):
        return touches
    return f"SELECT DISTINCT {', '.join(f'{q(c)} AS {q(k)}' for k, c in touches.items())} FROM {alias}"


def make(spec: ModelSpec, sql: str, reach: sql_reach.Reach, types_of: Callable[[str], dict[str, str]],
         params: list[str]) -> Plan:
    """The plan of a model. `types_of` gives the columns and types of a query over the inputs; it raises ValueError when
    the query does not run."""
    if reach.refused:
        raise CannotRebuild(reach.refused)
    out_types = types_of(sql)
    aliases = [i.alias for i in spec.inputs]
    inputs, sets, set_types = [], {}, {}
    for i in spec.inputs:
        use = reach.uses[i.alias]
        plan = InputPlan(i.alias, i.ref, "ignore" if i.on_change == "ignore" else "touched" if i.touches else "all",
                         why_full=use.why_full)
        inputs.append(plan)
        if plan.on_change != "touched":
            continue
        plan.touches = touches_sql(i.alias, i.touches)
        types = _checked_touches(i.alias, plan.touches, aliases, spec.key, types_of)
        plan.columns = [k for k in spec.key if k in types]
        if isinstance(i.touches, str):
            plan.touches = f"SELECT DISTINCT {', '.join(map(q, plan.columns))} FROM (\n{plan.touches}\n) AS touched"
        shape = tuple((k, _is_text(types[k])) for k in plan.columns)
        name = next((n for n, s in set_types.items() if s[0] == shape), f"__prism_touched_{len(sets) + 1}")
        sets.setdefault(name, []).append(i.alias)
        set_types.setdefault(name, (shape, types))
    around = sql_reach.circle({i.alias: i.touches for i in inputs if i.on_change == "touched"})
    if around:
        raise CannotRebuild(f"inputs {', '.join(around[:-1])} and {around[-1]} each read the other for \"a change here "
                            "touches\". When both change in one run, an old key can be missed. For one of them, choose "
                            "\"Build all rows\"")
    for plan in inputs:
        same, columns = reach.uses[plan.alias].same, types_of(f"SELECT * FROM {plan.alias}")
        for name, (_, types) in set_types.items():
            pairs = [(c, columns[c], k, types[k]) for k, c in same.items() if k in types]
            plan.filters[name] = _in_set(name, pairs) if pairs else None
    rows = {name: _in_set(name, [(k, out_types[k], k, types[k]) for k, _ in shape])
            for name, (shape, types) in set_types.items()}
    return Plan(inputs, sets, rows, params)


def _checked_touches(alias: str, sql: str, aliases: list[str], key: list[str],
                     types_of: Callable[[str], dict[str, str]]) -> dict[str, str]:
    """The key columns a `touches` gives, with their types."""
    where = f"input {alias}: \"a change here touches\""
    if model_steps.params_used(sql):
        raise CannotRebuild(f"{where} cannot use parameters")
    try:
        types = types_of(sql)
        reads = {t.name for t in sql_reach.parse(sql).find_all(sql_reach.exp.Table)}
    except ValueError as exc:
        raise CannotRebuild(f"{where} does not run: {exc}") from exc
    strange = [c for c in types if c not in key]
    if strange or not types:
        raise CannotRebuild(f"{where} gives {', '.join(strange)}. It can give key columns only: {', '.join(key)}")
    if alias not in reads:
        raise CannotRebuild(f"{where} does not read {alias}, so it cannot see which rows changed")
    return types


# Using the plan -----------------------------------------------------------------------------------------------------

def touched_keys(plan: Plan, views: Mapping[str, Frame], changed: Mapping[str, Frame], run: RunSql,
                 count: Callable[[Frame], int]) -> tuple[dict[str, Frame], dict[str, int]]:
    """The sets of touched keys that are not empty, and how many keys each input touched. `changed` has every version
    of each changed row of an input, so also the keys it touched before the change."""
    found = {}
    counts = {}
    for alias, rows in changed.items():
        keys = run(plan.input(alias).touches or "", {**views, alias: rows})
        counts[alias] = count(keys)
        if counts[alias]:
            found[alias] = keys
    out = {}
    for name, aliases in plan.sets.items():
        parts = {f"__part_{a}": found[a] for a in aliases if a in found}
        columns = ", ".join(map(q, plan.input(aliases[0]).columns))
        if len(parts) == 1:
            out[name] = next(iter(parts.values()))
        elif parts:
            out[name] = run("\nUNION ".join(f"SELECT {columns} FROM {p}" for p in parts), parts)
    return out, counts


def narrowed(plan: Plan, views: Mapping[str, Frame], keys: Mapping[str, Frame], run: RunSql) -> dict[str, Frame]:
    """The inputs with only the rows the touched keys need, where that is safe. Others stay as they are. Without a
    touched key, no input is read."""
    if not keys:
        return {a: run(f"SELECT * FROM {a} WHERE FALSE", {a: view}) for a, view in views.items()}
    out = dict(views)
    for i in plan.inputs:
        conditions = [i.filters[name] for name in keys]
        if conditions and all(conditions):
            out[i.alias] = run(f"SELECT i.* FROM {i.alias} AS i WHERE {' OR '.join(conditions)}",
                               {i.alias: views[i.alias], **keys})
    return out


def rows_with(plan: Plan, keys: Mapping[str, Frame], rows: Frame, run: RunSql, touched: bool = True) -> Frame:
    """The rows whose key was touched, or the ones whose key was not."""
    conditions = " OR ".join(plan.rows[name] for name in keys) or "FALSE"
    return run(f"SELECT i.* FROM {BUILT} AS i WHERE {'' if touched else 'NOT '}({conditions})", {BUILT: rows, **keys})


# What changed since the last run --------------------------------------------------------------------------------------

@dataclass
class Place:
    """Where the last run stopped: the save of each input it read, and what the rows were built from. It is the
    snapshot property `change_list.READ_UP_TO` of the model's table."""

    spec: str
    params: dict[str, Any]
    inputs: dict[str, dict[str, Any] | None]  # alias -> the input's save and its place in the change list
    all_rows_at: str  # the last build of all rows
    rows: int = 0  # in the model table after the run

    def dump(self) -> str:
        return json.dumps(vars(self), sort_keys=True, default=str)

    @classmethod
    def load(cls, text: str | None) -> Place | None:
        try:
            return cls(**json.loads(text)) if text else None
        except (TypeError, ValueError):  # written by a later PRISM: build all rows
            return None


def _own(spec: ModelSpec) -> dict[str, Any]:
    own = spec.model_dump(mode="json", include={"inputs", "build", "key", "params", "load"}, exclude_none=True)
    if own.get("load"):
        own["load"].pop("table_format", None)  # it decides how the rows are kept, not which rows (D198)
    return own


def model_print(spec: ModelSpec) -> str:
    """Of what decides the rows in the model alone. A run keeps it, so that the end of day check knows a table that another
    version of the model built (D209)."""
    def rows_only(part: Any) -> Any:  # a description, or which input starts a run, decides no rows
        if isinstance(part, dict):
            return {k: rows_only(v) for k, v in part.items() if k not in ("description", "on_change")}
        return [rows_only(v) for v in part] if isinstance(part, list) else part

    return hashlib.sha256(json.dumps(rows_only(_own(spec)), sort_keys=True, default=str).encode()).hexdigest()


def fingerprint(spec: ModelSpec, inputs: Mapping[str, Any]) -> str:
    """Of what decides the rows: the model's inputs, SQL, key, parameters and load, and each input's columns and key. The
    check and the saved place hold for this text only. `spec` is the model as it runs (modelling.with_keys), because the
    type of a key in another model decides the numbers of a link to it."""
    own = _own(spec)
    read = {}
    for alias, s in inputs.items():
        d = s.model_dump(mode="json", exclude_none=True)
        read[alias] = {"key": d["key"], "columns": d["columns"], "history": (d.get("datalake") or {}).get("history")}
    return hashlib.sha256(json.dumps([own, read], sort_keys=True, default=str).encode()).hexdigest()


def why_all(spec: ModelSpec, plan: Plan, place: Place | None, print_: str, params: Mapping[str, Any], now: datetime,
            *, asked: bool, checked: bool) -> tuple[str | None, bool]:
    """Why this run builds all rows, before any change is read; and whether its result can be compared with the rows
    that are there. It can when only time or a person asks for it: nothing but the waiting changes may differ."""
    if not checked:
        return ("Check changed rows has not passed for this version of the model and its inputs", False)
    if place is None:
        return ("No earlier run saved which changes it had read" if not asked else "You asked for it", False)
    if place.spec != print_:
        return ("The model or one of its inputs has a new version since the last run", False)
    other = [n for n in plan.params if str(place.params.get(n)) != str(params.get(n))]
    if other:
        return (f"{', '.join(other)} {'is' if len(other) == 1 else 'are'} not the same as in the last run", False)
    if asked:
        return "You asked for it", True
    every = (spec.load and spec.load.full_every) or FULL_EVERY
    if now - datetime.fromisoformat(place.all_rows_at) >= timedelta(minutes=freshness.minutes(every)):
        return f"All rows were last built more than {every} ago", True
    return None, True


def changed_keys(engine: Any, plan: InputPlan, table: tuple[str, str], before: dict[str, Any] | None,
                 now: dict[str, Any] | None) -> tuple[str | None, Frame | None]:
    """The keys of an input that changed since its last place: (why they cannot be known, None), (None, the keys), or
    (None, None) when nothing changed. This is "Reading it" of docs/change-list.md."""
    layer, name = table
    if plan.on_change == "ignore":
        return None, None
    if now is None or before is None:
        return f"{plan.ref} was not read from its own table on this engine, now or in the last run", None
    if now["snapshot"] == before["snapshot"]:
        return None, None
    if plan.on_change == "all":
        return f"{plan.ref} changed, and the model does not say which rows a change there touches", None
    if now.get("list") is None or before.get("list") is None:
        return f"{plan.ref} changed, and it keeps no change list, or did not keep one yet at the last run", None
    if not engine.has_save(layer, name, before["snapshot"]):
        return f"The table of {plan.ref} was made again or put back to an earlier time", None
    if now["list"] == before["list"]:  # a save of a model without a changed row (change_list.same_place)
        return None, None
    everything, keys = engine.listed_keys(layer, change_list.table_name(name), before["list"], now["list"])
    if keys is None:
        return f"The change list of {plan.ref} does not go back to the last run", None
    if everything:
        return f"The change list of {plan.ref} says that all its rows may have changed", None
    return None, keys


def too_many(touched: int, rows: int, limit: float) -> str | None:
    if touched <= FEW_ROWS or touched <= limit * rows:
        return None
    return (f"{touched} of {rows} rows are touched. That is more than {limit:.0%}, so building all rows is as quick"
            if rows else "The table has no rows yet")


def limit(settings: Settings) -> float:
    """models.changed_rows_limit of config.yaml: the share of the rows above which a run builds all of them."""
    value = settings.models.get("changed_rows_limit", LIMIT)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= 1:
        _log.warning("config.yaml models.changed_rows_limit is not used: %r is not a number above 0 and up to 1", value)
        return LIMIT
    return float(value)


class Ops(Protocol):
    """What a run needs from its engine: rows as frames, and SQL over them."""

    def run(self, sql: str, frames: Mapping[str, Frame]) -> Frame: ...

    def count(self, frame: Frame) -> int: ...

    def keep(self, frame: Frame) -> Frame:
        """The same rows, worked out once."""

    def versions(self, alias: str, keys: Frame, columns: list[str], saves: tuple[int, int]) -> Frame:
        """Every version of the input's rows with these key hashes that a run can have read: for an object also the
        closed ones. A model's table has no closed rows, so there it is the rows as of the two saves, the one that the
        last run read and the one of this run."""

    def written(self) -> Frame | None:
        """The model's table as it is before the run."""


class Rebuild:
    """One run of a model with `rebuild: changed`: which rows it builds and why, and the place it saves."""

    def __init__(self, settings: Settings, engine: Any, spec: ModelSpec, plan: Plan, tables: Mapping[str, tuple[str, str]],
                 print_: str, params: Mapping[str, Any], started: datetime, *, asked: bool, checked: bool):
        self.spec, self.plan, self.print, self.started = spec, plan, print_, started
        self.limit = limit(settings)
        self.params = {n: params.get(n) for n in plan.params}
        self.load = change_list.Load(params.get("run_id"), started, params.get("business_date"))
        self.before = Place.load(engine.model_place(spec.layer, spec.model))
        # Taken before the rows are read: a load that ends in between is then read again by the next run
        self.saves = {alias: engine.save_place(*table) for alias, table in tables.items()}
        self.why, self.compare = why_all(spec, plan, self.before, print_, params, started, asked=asked, checked=checked)
        self.changed: dict[str, Frame] = {}
        self.keys: dict[str, Frame] = {}  # the sets of touched keys
        self.counts: dict[str, int] = {}
        self.old: Frame | None = None  # the rows of the table whose key is touched
        self.ignored: list[str] = []
        self.corrected: int | None = None
        if self.before is None or self.before.spec != print_:
            return
        for i in plan.inputs:
            was, now = self.before.inputs.get(i.alias), self.saves[i.alias]
            if i.on_change == "ignore" and now != was:
                self.ignored.append(i.ref)
            if self.why is not None and not self.compare:
                continue
            reason, keys = changed_keys(engine, i, tables[i.alias], was, now)
            if reason:
                self.why, self.compare = self.why or reason, False
            elif keys is not None:
                self.changed[i.alias] = keys

    @property
    def all_rows(self) -> bool:
        return self.why is not None

    def reads(self, alias: str) -> int | None:
        """The save of an input that this run reads and notes as its place. For a model input it must be this one: when
        another run writes that table meanwhile, its older rows are gone for the next run."""
        save = self.saves[alias]
        return save["snapshot"] if save else None

    def narrow(self, views: Mapping[str, Frame], ops: Ops, columns: Callable[[Frame], list[str]]) -> Mapping[str, Frame]:
        """The inputs for this run: what the touched keys need, or all of them."""
        if self.all_rows and not self.compare:
            return views
        assert self.before is not None or not self.changed
        changed = {a: ops.versions(a, keys, columns(views[a]), (self.before.inputs[a]["snapshot"], self.saves[a]["snapshot"]))
                   for a, keys in self.changed.items()}

        def kept(sql: str, frames: Mapping[str, Frame]) -> Frame:
            return ops.keep(ops.run(sql, frames))

        self.keys, self.counts = touched_keys(self.plan, views, changed, kept, ops.count)
        if self.all_rows:
            return views
        assert self.before is not None
        table = ops.written()
        if table is None:
            self.why = "The model has no table on this engine yet"
            return views
        self.old = ops.keep(rows_with(self.plan, self.keys, table, ops.run))
        self.why = too_many(max(ops.count(self.old), sum(self.counts.values())), self.before.rows, self.limit)
        return views if self.all_rows else narrowed(self.plan, views, self.keys, kept)

    def pick(self, rows: Frame, ops: Ops) -> Frame:
        return rows if self.all_rows else rows_with(self.plan, self.keys, rows, ops.run)

    def compared(self, changed: Frame | None, ops: Ops) -> None:
        """After a build of all rows: how many rows it changed that no waiting change explains. `changed` has the key
        columns of each row it wrote or removed."""
        if self.all_rows and self.compare and not self.ignored:
            self.corrected = 0 if changed is None else ops.count(rows_with(self.plan, self.keys, changed, ops.run, touched=False))

    def place(self, rows: int) -> str:
        inputs = dict(self.saves)
        if not self.all_rows:
            assert self.before is not None
            inputs |= {a: self.before.inputs.get(a) for a in self.plan.ignored()}  # still waiting for all rows
        at = self.started.isoformat() if self.all_rows or self.before is None else self.before.all_rows_at
        return Place(self.print, self.params, inputs, at, rows).dump()

    def moved(self, rows: int) -> bool:
        """Whether a run that wrote no row still has a new place to save."""
        return self.before is None or self.place(rows) != self.before.dump()

    def record(self, rows: int, total: int) -> dict[str, Any]:
        """What the Runs page shows."""
        out: dict[str, Any] = {"mode": "all" if self.all_rows else "changed", "rows": rows, "of": total}
        if self.all_rows:
            out["reason"] = self.why
            if self.corrected is not None:
                out["corrected"] = self.corrected
        else:
            out["inputs"] = [{"ref": self.plan.input(a).ref, "alias": a, "rows": n} for a, n in self.counts.items() if n]
        if self.ignored:
            out["ignored"] = self.ignored
        return out


def said(record: Mapping[str, Any]) -> str:
    """The same in words, for the run's message and log."""
    waiting = f" Changes in {', '.join(record['ignored'])} wait for the next build of all rows." if record.get("ignored") else ""
    if record["mode"] == "changed":
        if not record["inputs"]:
            return f"Nothing changed, so no row was built.{waiting}"
        parts = ", ".join(f"{i['rows']} from {i['ref']}" for i in record["inputs"])
        return f"{record['rows']} of {record['of']} rows built. Touched keys: {parts}.{waiting}"
    wrong = record.get("corrected")
    found = "" if wrong is None else " Every other row was already right." if not wrong else \
        f" Warning: {wrong} rows were wrong, and no waiting change explains it. Check what a change touches."
    return f"All rows built. {record['reason']}.{found}{waiting}"
