"""The change list of a table (D187): one small row for each key a load touched, with the columns that changed.

It is a table of its own, `datalake.<table>_changes`, that is only added to. The engine saves the list first. The
datalake save after it carries the id of that list snapshot as a snapshot property. So a reader that takes the id from
the datalake's latest save, and reads the list from where it stopped up to that id, never misses a change. When the
datalake save fails the id does not move, and the next run lists its changes again.

A load that cannot give a complete list writes one row of type A: everything may have changed, read the whole table.

A model that builds only its changed rows keeps one too, `<layer>.<model>_changes`, so another model can follow it (D196). That
list does not name the columns: it would mean reading the old rows once more, and no reader needs them.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

from prism.core import standard_columns
from prism.core.config import Settings
from prism.core.run_log import log
from prism.core.spec import PARENT_KEY, ObjectSpec
from prism.core.types import arrow_type

SUFFIX = "_changes"
POSITION = "prism.change-list"  # on a datalake save: the list snapshot that has every change up to this save
READ_UP_TO = "prism.inputs"  # on a model's save: which changes of its inputs it has read (D192, changed_rows.Place)
ALL_FROM = "prism.change-list-all"  # with it: the time of the load that wrote A, so its next parts write A too
NEW, CHANGED, GONE, ALL = "I", "U", "D", "A"
LOAD_COLUMNS = ("batch_id", "load_timestamp", "etl_business_date", "load_date")
SHOW_DAYS = 30
SHOW_LOADS = 100
PART = re.compile(r"_p\d{5}$")  # one part of a big JSON file


def table_name(table: str) -> str:
    return f"{table}{SUFFIX}"


def schema(settings: Settings, spec: ObjectSpec | None) -> pa.Schema:
    """The keys, what happened, and the load, with the load columns under the names in use (D182). A model has no spec
    here: the list is the same, and its load is the run."""
    fields = [pa.field(n, pa.string()) for n in ("key_hash", *parent_columns(spec))]
    fields += [pa.field("change_type", pa.string()), pa.field("changed_columns", pa.list_(pa.string()))]
    for i in LOAD_COLUMNS:
        col = standard_columns.BY_ID[i]
        fields.append(pa.field(standard_columns.name(settings, col), arrow_type(col.type)))
    return pa.schema(fields)


def parent_columns(spec: ObjectSpec | None) -> list[str]:
    """The key of the record a child table's row came from; an object's own table and a model have none."""
    return [PARENT_KEY] if spec is not None and any(c.name == PARENT_KEY for c in spec.columns) else []


def compared_columns(spec: ObjectSpec) -> list[str]:
    """The source columns that make a new version when they change: the ones the record hash covers."""
    from prism.connectors.file_csv.connector import hashed_columns

    hashed = hashed_columns(spec)
    return [c.name for c in spec.columns if c.name in hashed and c.name not in spec.key and c.name != PARENT_KEY]


def left_out_columns(spec: ObjectSpec, in_table: Iterable[str], layout: Iterable[str]) -> list[str]:
    """Columns the table still has and the spec no longer sends to the datalake. A new version has them blank, so a
    value that was there is a change too."""
    known = {*layout, *(c.name for c in spec.columns if not c.staging_only)}
    return [n for n in in_table if n not in known]


@dataclass(frozen=True)
class Load:
    """The load a change belongs to."""

    batch_id: str | None
    at: datetime
    business_date: date | None

    @classmethod
    def of(cls, settings: Settings, row: Mapping[str, Any]) -> Load:
        return cls(*(row.get(settings.col(n)) for n in ("batch_id", "load_timestamp", "etl_business_date")))

    def columns(self, settings: Settings) -> dict[str, Any]:
        return {settings.col("batch_id"): self.batch_id, settings.col("load_timestamp"): self.at,
                settings.col("etl_business_date"): self.business_date, "load_date": self.at.date()}


def starts_over(last_save: Mapping[str, str] | None, now: datetime) -> bool:
    """Whether this load writes A. `last_save` is the summary of the datalake's latest save. It has no position when
    the table is new, the list was off, or another tool wrote the save. The next parts of a load that wrote A do the
    same, so a first load in many parts does not list millions of new keys."""
    return not last_save or not last_save.get(POSITION) or last_save.get(ALL_FROM) == now.isoformat()


def same_place(last_save: Mapping[str, str] | None) -> dict[str, str]:
    """What a save without a changed row carries: the list goes no further, and a reader still finds its place."""
    at = (last_save or {}).get(POSITION)
    return {POSITION: at} if at else {}


def is_list(columns: Iterable[str]) -> bool:
    """Whether a table is a change list, by its columns. A model's own table always has created_ts."""
    names = set(columns)
    return {"key_hash", "change_type", "changed_columns"} <= names and "created_ts" not in names


def save_properties(list_snapshot: int, everything: bool, now: datetime) -> dict[str, str]:
    """What the datalake save after the list carries. Called when the list is saved, so it also goes in the run log."""
    log("Change list: one row that says everything may have changed" if everything else
        f"Change list: saved as snapshot {list_snapshot}")
    return {POSITION: str(list_snapshot), **({ALL_FROM: now.isoformat()} if everything else {})}


def rows_of(settings: Settings, spec: ObjectSpec | None, load: Load, changes: Iterable[dict[str, Any]]) -> pa.Table:
    """Changes as an Arrow table: each has key_hash and change_type, and for U changed_columns."""
    shape, about = schema(settings, spec), load.columns(settings)
    return pa.Table.from_pylist([{**about, **c} for c in changes], schema=shape)


def net_changes(spec: ObjectSpec, types: Mapping[str, pa.DataType], before: Mapping[str, dict[str, Any]],
                after: Mapping[str, dict[str, Any] | None], left_out: Iterable[str] = ()) -> list[dict[str, Any]]:
    """One change for each key with a new version: what the whole load did to it. `after` has no row for a key that is
    gone, also when it came and went in the same load. `left_out` are the columns a new version has blank."""
    names, parent = compared_columns(spec), parent_columns(spec)
    pairs = [(k, before[k], new) for k, new in after.items() if new is not None and k in before]
    # The new values as a table gives them back, so 1.5 and 1.50 are the same amount
    typed = pa.Table.from_pylist([{n: new.get(n) for n in names} for _, _, new in pairs],
                                 schema=pa.schema([pa.field(n, types[n]) for n in names])).to_pylist()
    left_out = list(left_out)
    differs = {k: [*(n for n in names if old.get(n) != new[n]), *(n for n in left_out if old.get(n) is not None)]
               for (k, old, _), new in zip(pairs, typed)}
    out = []
    for k, new in after.items():
        kind = GONE if new is None else CHANGED if k in before else NEW
        out.append({"key_hash": k, **{n: (new or before.get(k) or {}).get(n) for n in parent}, "change_type": kind,
                    "changed_columns": differs[k] if kind == CHANGED else None})
    return out


def gone(spec: ObjectSpec, rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The changes for datalake rows that a load closed."""
    return [{**{n: r[n] for n in ("key_hash", *parent_columns(spec))}, "change_type": GONE} for r in rows]


# What the pages show ----------------------------------------------------------------------------------------------

@contextmanager
def _finder(settings: Settings, engine: str) -> Iterator[Callable[[str], Any]]:
    """Opens a table of the datalake by name, or gives None when it is not there. Without the run lock, so a page does
    not wait for a load (D125)."""
    if engine == "spark":
        from prism.engine.spark_iceberg import static_table

        yield lambda name: static_table(settings, "datalake", name)
        return
    from prism.engine.local_iceberg import LocalTableCounts

    tables = LocalTableCounts(settings)
    try:
        yield lambda name: tables.find("datalake", name)
    finally:
        tables.close()


def has_table(settings: Settings, table: str) -> bool:
    """Whether a datalake table has a change list on either engine. It stays when the list is turned off."""
    for engine in ("local", "spark"):
        with _finder(settings, engine) as find:
            if find(table_name(table)) is not None:
                return True
    return False


def recent(settings: Settings, spec: ObjectSpec, engine: str | None = None, days: int = SHOW_DAYS) -> dict[str, Any]:
    """The changes of the newest loads in the last days, for the object and its child tables, newest first. It reads
    the list only, and creates nothing."""
    from prism.core import catalog

    name = catalog.resolve_engine(settings, engine)
    since = (datetime.now(timezone.utc) - timedelta(days=days)).date()
    loads: dict[str, dict[str, Any]] = {}
    found = False
    with _finder(settings, name) as find:
        for part in (spec, *spec.child_specs()):
            tbl = find(table_name(part.table_name))
            if tbl is None:
                continue
            found = True
            for batch, at, counts in _by_batch(settings, tbl, since):
                load = loads.setdefault(batch, {"batch_id": batch, "time": at.isoformat(), "tables": []})
                load["tables"].append({"object": part.object, "table": part.table_name, **counts})
    newest = sorted(loads.values(), key=lambda x: (x["time"], x["batch_id"]), reverse=True)
    return {"on": spec.datalake.change_list, "exists": found, "engine": name, "days": days,
            "total_loads": len(newest), "loads": newest[:SHOW_LOADS]}


def _by_batch(settings: Settings, tbl, since: date) -> list[tuple[str, datetime, dict[str, Any]]]:
    from pyiceberg.expressions import GreaterThanOrEqual

    wanted = tuple(f.name for f in tbl.schema().fields if f.name not in ("key_hash", PARENT_KEY))
    data = standard_columns.arrange(settings, "datalake", tbl.scan(
        row_filter=GreaterThanOrEqual("load_date", since), selected_fields=wanted).to_arrow())
    batch, at = settings.col("batch_id"), settings.col("load_timestamp")
    out: dict[str, tuple[datetime, dict[str, Any]]] = {}
    for r in data.group_by([batch, "change_type"]).aggregate([("change_type", "count"), (at, "max")]).to_pylist():
        load = PART.sub("", r[batch] or "")
        when, counts = out.get(load, (r[f"{at}_max"], {"all": False, "new": 0, "changed": 0, "gone": 0, "columns": []}))
        if r["change_type"] == ALL:
            counts["all"] = True
        else:
            counts[{NEW: "new", CHANGED: "changed", GONE: "gone"}[r["change_type"]]] += r["change_type_count"]
        out[load] = (max(when, r[f"{at}_max"]), counts)
    changed = data.select([batch, "changed_columns"])
    columns = pa.table({batch: pc.take(changed[batch], pc.list_parent_indices(changed["changed_columns"])),
                        "column": pc.list_flatten(changed["changed_columns"])})
    each: dict[str, dict[str, int]] = {}
    for r in columns.group_by([batch, "column"]).aggregate([("column", "count")]).to_pylist():
        load = each.setdefault(PART.sub("", r[batch] or ""), {})
        load[r["column"]] = load.get(r["column"], 0) + r["column_count"]
    for load, names in each.items():
        out[load][1]["columns"] = [{"name": n, "rows": c} for n, c in sorted(names.items(), key=lambda x: (-x[1], x[0]))]
    return [(load, when, counts) for load, (when, counts) in out.items()]
