"""Check changed rows (D192): does a model that builds only its changed rows give the same table as a full build?

A wrong `touches` leaves old values in the table and gives no error, so nobody should have to trust it. The check takes
some rows of each input and changes them in memory: new values, another parent, new rows, rows that are gone. After each
change it builds the model both ways and compares the tables. Nothing is written but the result of the check. It uses
DuckDB, and Spark runs the same SQL.

The result belongs to the exact text of the model and its inputs. When one of them changes, runs build all rows until
the check passes again.
"""

from __future__ import annotations

import json
import random
from collections.abc import Iterable
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

from prism.core import catalog, changed_rows, model_steps, modelling, sql_reach
from prism.core.config import Settings
from prism.core.model_spec import ModelSpec
from prism.core.row_hash import key_hash, record_hash

ROUNDS = 25  # changes to try for each input, and then for all inputs together
ROWS = 150  # rows of each input
SHOWN = 5
TOGETHER = "all inputs together"


def check(settings: Settings, domain: str, model: str, rounds: int = ROUNDS, seed: int = 7) -> dict[str, Any]:
    """Run the check for the saved model and keep its result. Raises ModelError when the model does not build."""
    spec, _ = modelling.load_model(settings, domain, model)
    result = compare(settings, spec, rounds, seed)
    path = modelling._paths(settings, domain, model)["check"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


def compare(settings: Settings, spec: ModelSpec, rounds: int = ROUNDS, seed: int = 7) -> dict[str, Any]:
    if spec.load is None or spec.load.rebuild != "changed":
        raise modelling.ModelError("This model builds all rows, so there is nothing to check. Set Rebuild to only the "
                                   "changed rows first")
    specs = modelling.input_specs(settings, spec)
    result: dict[str, Any] = {"fingerprint": changed_rows.fingerprint(modelling.with_keys(settings, spec), specs), "passed": False, "rounds": rounds,
                              "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "inputs": [], "error": None}
    try:
        plan = modelling.changed_rows_plan(settings, spec, specs)
    except changed_rows.CannotRebuild as exc:
        return {**result, "error": str(exc)}
    with modelling._LocalOps(settings, None, spec, model_steps.resolve_params(spec)) as ops:
        result["inputs"] = _tried(plan, _Trial(settings, spec, plan, specs, ops, random.Random(seed)), rounds)
    result["passed"] = all(r["status"] != "failed" for r in result["inputs"])
    return result


def _tried(plan: changed_rows.Plan, trial: "_Trial", rounds: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    tried = [i for i in plan.inputs if i.on_change == "touched"]
    for i in plan.inputs:
        if i in tried:
            out.append({"alias": i.alias, "ref": i.ref, **trial.run([i.alias], rounds)})
        else:
            why = "A change here waits for the next build of all rows" if i.on_change == "ignore" else \
                "A change here builds all rows"
            out.append({"alias": i.alias, "ref": i.ref, "status": "left_out", "message": why, "rows": []})
    if len(tried) > 1 and all(r["status"] != "failed" for r in out):
        out.append({"alias": None, "ref": TOGETHER, **trial.run([i.alias for i in tried], rounds)})
    return out


class _Trial:
    """The model over some rows of its inputs, in memory."""

    def __init__(self, settings: Settings, spec: ModelSpec, plan: changed_rows.Plan, specs: dict[str, Any],
                 ops: Any, rng: random.Random):
        self.spec, self.plan, self.ops, self.rng = spec, plan, ops, rng
        self.keys = {a: list(s.key) for a, s in specs.items()}
        self.history = {i.alias for i in spec.inputs if i.read == "history"}
        self.filters = {i.alias: i.filter for i in spec.inputs if i.filter and i.filter.strip()}
        with modelling._planning(settings, spec, specs) as (sql, reach, _):
            self.sql, self.joined = sql, reach.joined
        self.tables = self._some_rows(settings)
        self.pools: dict[tuple[str, str], list[Any]] = {}
        for alias, table in self.tables.items():
            for name in table.schema.names:
                self.pools[alias, name] = [v for v in table[name].unique().to_pylist() if v is not None]
        for a, b in self.joined:  # so a changed row finds a match on the other side
            both = [*self.pools[a], *self.pools[b]]
            self.pools[a], self.pools[b] = both, both

    def _some_rows(self, settings: Settings) -> dict[str, pa.Table]:
        """Rows that join with each other, as far as the data has them, and some that do not."""
        out: dict[str, pa.Table] = {}
        con = modelling._connect()
        try:
            with catalog.engine_session(settings) as engine:
                whole = {i.alias: modelling._raw_input(settings, engine, con, self.spec.domain, i, 0)[0]
                         for i in self.spec.inputs}
        finally:
            con.close()
        for alias, table in whole.items():
            match = pa.array([False] * table.num_rows)
            for a, b in [*self.joined, *((b, a) for a, b in self.joined)]:
                if a[0] in out and b[0] == alias:
                    values = {str(v) for v in out[a[0]][a[1]].to_pylist() if v is not None}
                    match = pc.or_(match, pa.array([str(v) in values for v in table[b[1]].to_pylist()], pa.bool_()))
            linked = table.filter(match).slice(0, ROWS * 2 // 3)
            others = table.filter(pc.invert(match)).slice(0, ROWS - linked.num_rows)
            out[alias] = pa.concat_tables([linked, others]).combine_chunks()
        return out

    # Building both ways -------------------------------------------------------------------------------------
    def _views(self, tables: dict[str, pa.Table]) -> dict[str, pa.Table]:
        return {a: self.ops.run(f"SELECT * FROM {a} WHERE ({self.filters[a]})", {a: t}) if a in self.filters else t
                for a, t in tables.items()}

    def _rows(self, output: pa.Table) -> dict[str, tuple[str, dict[str, Any]]]:
        """key hash -> (record hash, row): one row for each key, as a run writes it."""
        out: dict[str, tuple[str, dict[str, Any]]] = {}
        for r in output.to_pylist():
            k, h = key_hash(r, self.spec.key), record_hash(r, output.schema.names)
            if k not in out or h < out[k][0]:
                out[k] = (h, r)
        return out

    def _merged(self, before: dict, built: dict, gone: Iterable[str]) -> dict:
        drop = set(gone) if self.spec.load and self.spec.load.delete_missing else set()
        return {**{k: v for k, v in before.items() if k in built or k not in drop}, **built}

    def _changed_only(self, table: dict, views: dict[str, pa.Table], changed: dict[str, pa.Table],
                      shape: pa.Schema) -> dict:
        keys, _ = changed_rows.touched_keys(self.plan, views, changed, self.ops.run, self.ops.count)
        output = self.ops.run(self.sql, changed_rows.narrowed(self.plan, views, keys, self.ops.run))
        built = self._rows(changed_rows.rows_with(self.plan, keys, output, self.ops.run))
        old = pa.Table.from_pylist([{**r, "__k": k} for k, (_, r) in table.items()],
                                   schema=shape.append(pa.field("__k", pa.string())))
        return self._merged(table, built, changed_rows.rows_with(self.plan, keys, old, self.ops.run)["__k"].to_pylist())

    def run(self, aliases: list[str], rounds: int) -> dict[str, Any]:
        tables = dict(self.tables)
        output = self.ops.run(self.sql, self._views(tables))
        table = self._rows(output)
        reached = 0
        for _ in range(rounds):
            changed = {}
            for a in aliases:
                tables[a], changed[a] = self._change(a, tables[a])
            views = self._views(tables)
            full = self._merged(table, self._rows(self.ops.run(self.sql, views)), table)
            some = self._changed_only(table, views, changed, output.schema)
            if {k: v[0] for k, v in full.items()} != {k: v[0] for k, v in some.items()}:
                return {"status": "failed", **self._differences(full, some)}
            reached += {k: v[0] for k, v in full.items()} != {k: v[0] for k, v in table.items()}
            table = full
        note = f"{rounds} changes tried, and both ways gave the same table" if reached else \
            f"{rounds} changes tried, but none of them changed a row of the result, so this shows little"
        return {"status": "passed", "message": note, "rows": [], "reached": reached}

    def _differences(self, full: dict, some: dict) -> dict[str, Any]:
        rows = []
        for k in {**full, **some}:
            if k in full and k in some and full[k][0] == some[k][0]:
                continue
            problem = "missing" if k not in some else "should be gone" if k not in full else "has old values"
            row = (full.get(k) or some[k])[1]
            rows.append({"key": {c: catalog._json_value(row[c]) for c in self.spec.key}, "problem": problem})
        n = len(rows)
        return {"message": f"{n} {'row is' if n == 1 else 'rows are'} not the same as in a build of all rows",
                "rows": rows[:SHOWN]}

    # Changing rows --------------------------------------------------------------------------------------------
    def _change(self, alias: str, table: pa.Table) -> tuple[pa.Table, pa.Table]:
        """The input after a few changes, and every version of the rows that changed."""
        rows, key, rng = table.to_pylist(), self.keys[alias], self.rng
        names = [n for n in table.schema.names if n not in key]
        links = [c for a, c in {x for pair in self.joined for x in pair} if a == alias and c in names]
        used = [c for c in sql_reach.columns_named(self.sql) if c in names] or names
        before: list[dict[str, Any]] = []
        ids = set()
        for _ in range(rng.randint(1, 3)):
            kind = rng.choice(("value", "value", "link", "link", "new", "gone")) if rows else "new"
            old = rng.choice(rows) if rows else {n: None for n in table.schema.names}
            if kind == "gone" and alias not in self.history:
                rows = [r for r in rows if r is not old]
                before.append(old)
                ids.add(_id(old, key))
                continue
            new = dict(old)
            for c in key if kind == "new" else [rng.choice(links if kind == "link" and links else used)]:
                new[c] = self._value(alias, c, table.schema.field(c), fresh=kind == "new")
            if kind == "new":
                for c in links:
                    new[c] = self._value(alias, c, table.schema.field(c))
            same = [r for r in rows if _id(r, key) == _id(new, key)]
            before += same
            ids.add(_id(new, key))
            if alias not in self.history:  # one row for each key
                rows = [r for r in rows if _id(r, key) != _id(new, key)]
            rows.append(new)
        after = [r for r in rows if _id(r, key) in ids]
        # Types can hold the new values: they come from the same column, or were made for its type
        return (pa.Table.from_pylist(rows, schema=table.schema), pa.Table.from_pylist([*before, *after], schema=table.schema))

    def _value(self, alias: str, column: str, field: pa.Field, fresh: bool = False) -> Any:
        """A value for a column: one that another row has, one that no row has, or now and then a blank."""
        rng = self.rng
        if field.nullable and not fresh and rng.random() < 0.08:
            return None
        pool = self.pools[alias, column]
        value = rng.choice(pool) if pool else None
        if not fresh and rng.random() < 0.75 and value is not None:
            return _fitting(value, field.type)
        return _fitting(_another(value, field.type, rng), field.type)


def _id(row: dict[str, Any], key: list[str]) -> str:
    return key_hash(row, key)


def _another(value: Any, t: pa.DataType, rng: random.Random) -> Any:
    n = rng.randint(1, 9999)
    if pa.types.is_boolean(t):
        return not value
    if pa.types.is_integer(t):
        return n if (value or 0) + n >= 2 ** 31 else (value or 0) + n
    if pa.types.is_floating(t) or pa.types.is_decimal(t):
        return Decimal(n % 90) / 10
    if pa.types.is_timestamp(t):
        return (value or datetime(2026, 1, 1, tzinfo=timezone.utc if t.tz else None)) + timedelta(minutes=n)
    if pa.types.is_date(t):
        return (value or date(2026, 1, 1)) + timedelta(days=n % 60)
    return f"{value or 'x'}-{n}" if pa.types.is_string(t) or pa.types.is_large_string(t) else value


def _fitting(value: Any, t: pa.DataType) -> Any:
    """The value as the column's type, or a blank when it is not one: the two sides of a join can have other types."""
    try:
        if pa.types.is_string(t) or pa.types.is_large_string(t):
            return str(value)
        return pa.scalar(value, type=t).as_py()
    except (pa.ArrowException, TypeError, ValueError, OverflowError):
        return None
