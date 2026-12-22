"""The columns PRISM adds to every table, defined once (D182).

Both engines build their tables from this list, so a table has the same standard columns in the same places whatever
the source type is. The Standards page shows the list, and changes the names of the load and history columns. Names
the page changed are kept in settings.local.yaml and win over config.yaml. A table made with an earlier name is
renamed in place at its next load, and read under the new name before that.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from prism.core.config import DEFAULT_LANDING_COLUMNS, DEFAULT_SCD2_COLUMNS, Settings
from prism.core.spec import PARENT_KEY, SNAKE_CASE, ObjectSpec

LOCAL_KEY = "standard_columns"  # the block in settings.local.yaml
ROW_NUMBER = "source_row_number"


@dataclass(frozen=True)
class StandardColumn:
    id: str
    group: str  # key, load, history or audit
    type: str
    meaning: str
    staging: bool = False
    datalake: bool = False
    base: bool = False
    first: bool = False  # before the source columns; the rest come after them
    only: str | None = None  # history: tables that keep history; child: child tables; spark: the Spark engine


def _load(id: str, type: str, meaning: str, base: bool = False) -> StandardColumn:
    return StandardColumn(id, "load", type, meaning, staging=True, datalake=True, base=base)


def _history(id: str, type: str, meaning: str) -> StandardColumn:
    return StandardColumn(id, "history", type, meaning, datalake=True, base=True, only="history")


# In table order. A table takes the ones for its layer; the source columns sit between `first` ones and the rest.
COLUMNS: tuple[StandardColumn, ...] = (
    StandardColumn("key_hash", "key", "string", "One value made from the key columns. Rows with the same key have "
                   "the same value.", datalake=True, base=True, first=True),
    StandardColumn(PARENT_KEY, "key", "string", "The key_hash of the record this row came from.",
                   staging=True, datalake=True, first=True, only="child"),
    _load("batch_id", "string", "The load that brought this row.", base=True),
    _load("load_timestamp", "timestamp", "When PRISM loaded this row, in UTC."),
    _load("record_hash", "string", "One value made from the row's own columns. PRISM compares it to find changed rows.",
          base=True),
    _load("op_type", "string", "What happened to the row at the source: I new, U changed, D deleted."),
    _load("schema_version", "int", "The version of the spec that read this row."),
    _load("source_file", "string", "The file this row came from.", base=True),
    _load("etl_business_date", "date", "The business date of the load.", base=True),
    StandardColumn("load_date", "load", "date", "The date part of the load time. The datalake is split into folders "
                   "by this date.", datalake=True),
    StandardColumn("created_ts", "audit", "timestamp", "When this key was first written, in UTC.", base=True),
    StandardColumn("updated_ts", "audit", "timestamp", "When this row was last written, in UTC.", base=True),
    _history("effective_from", "timestamp", "When this version of the row starts."),
    _history("effective_to", "timestamp", "When this version of the row ends. The latest version has a far future date."),
    _history("is_current", "string", "Y for the latest version of a row, N for older ones."),
    StandardColumn(ROW_NUMBER, "load", "int", "The row's place in its file. When a key comes twice, the last row "
                   "wins.", staging=True, only="spark"),
)
BY_ID = {c.id: c for c in COLUMNS}


class StandardColumnError(ValueError):
    """A name that cannot be used; the message is safe to show."""


def can_rename(col: StandardColumn) -> bool:
    return col.id in DEFAULT_LANDING_COLUMNS or col.id in DEFAULT_SCD2_COLUMNS


def name(settings: Settings, col: StandardColumn) -> str:
    """The column's name in tables, for example record_effective_date for effective_from."""
    if col.id in settings.landing_columns:
        return settings.landing_columns[col.id]
    return settings.scd2_columns.get(col.id, col.id)


def in_layer(layer: str) -> list[StandardColumn]:
    """A layer's standard columns, in table order."""
    return [c for c in COLUMNS if getattr(c, layer)]


def in_order(settings: Settings, layer: str, names: Iterable[str]) -> list[str]:
    """The columns of a table in standard order: the keys, the source columns as they come, then the rest."""
    names = list(names)
    have = set(names)
    first = [n for c in in_layer(layer) if c.first and (n := name(settings, c)) in have]
    last = [n for c in in_layer(layer) if not c.first and (n := name(settings, c)) in have]
    fixed = {*first, *last}
    return first + [n for n in names if n not in fixed] + last


def moves(now: list[str], wanted: list[str]) -> list[tuple[str, str | None]]:
    """The steps from one column order to another: (column, the column it goes after, None for first)."""
    now, out = list(now), []
    for i, col in enumerate(wanted):
        if now[i] != col:
            now.remove(col)
            now.insert(i, col)
            out.append((col, wanted[i - 1] if i else None))
    return out


# Names used before ------------------------------------------------------------------------------------------------

def earlier_names(settings: Settings, names: Iterable[str], source: Iterable[str] = ()) -> dict[str, str]:
    """Columns of a table that still have an earlier name of a standard column -> the name in use now. `source` are
    the object's own columns. A load column is in every table, so a table without its present name has it under an
    old one, even when the spec now has a source column of that name. A table without history has no history columns,
    so there the source column is meant."""
    have, own, out = set(names), set(source), {}
    defaults = {**DEFAULT_LANDING_COLUMNS, **DEFAULT_SCD2_COLUMNS}
    for col in COLUMNS:
        if not can_rename(col) or (current := name(settings, col)) in have:
            continue
        for old in dict.fromkeys([*reversed(settings.earlier_columns.get(col.id, [])), defaults[col.id]]):
            if old in have and old != current and not (col.group == "history" and old in own):
                out[old] = current
                break
    return out


def arranged(settings: Settings, layer: str, names: list[str], of_object: bool = False) -> list[tuple[str, str]]:
    """(name in the table, name to show) of each column, in standard order."""
    if layer not in ("staging", "datalake") and not (layer == "base" and of_object):
        return [(n, n) for n in names]  # base also holds model tables, whose columns are the model's own
    new = earlier_names(settings, names)
    stored = {new.get(n, n): n for n in names}
    return [(stored[n], n) for n in in_order(settings, layer, stored)]


def arrange(settings: Settings, layer: str, data: Any, of_object: bool = False) -> Any:
    """An Arrow table read as it is stored, with today's names and the standard order. A table changes on disk only
    when it is loaded, so a page or a model reads an older one through this."""
    shown = arranged(settings, layer, data.column_names, of_object)
    if [new for _, new in shown] == data.column_names:
        return data
    return data.select([old for old, _ in shown]).rename_columns([new for _, new in shown])


# Checks -----------------------------------------------------------------------------------------------------------

def _taken(settings: Settings, spec: ObjectSpec, renamed: dict[str, str] | None = None) -> list[tuple[str, str]]:
    """(source column, table) for each source column with the name of a standard column of its table."""
    tables = [("", spec), *((t.object, t) for t in spec.child_specs())]
    layers = ["staging", "datalake"] + (["base"] if spec.base.enabled else [])
    names = {(renamed or {}).get(c.id) or name(settings, c) for layer in layers for c in in_layer(layer)
             if c.only != "child"}  # a child table's own check covers that one
    names |= {old for i, earlier in settings.earlier_columns.items() if BY_ID[i].group == "history" for old in earlier
              if old != name(settings, BY_ID[i])}  # a table may still have its history under that name
    return [(c.name, where) for where, table in tables for c in table.columns if c.name in names]


def clash(settings: Settings, spec: ObjectSpec) -> str | None:
    """What to tell the person when a source column has the name of a column PRISM adds, else None."""
    found = _taken(settings, spec)
    if not found:
        return None
    names = sorted({c for c, _ in found})
    many = len(names) > 1
    used = {name(settings, c) for c in COLUMNS}
    return (f"PRISM {'adds' if used & set(names) else 'has used'} {'columns' if many else 'a column'} named "
            f"{', '.join(names)} {'to' if used & set(names) else 'in'} every table. "
            f"Give the source column{'s' if many else ''} another name.")


# Settings page ----------------------------------------------------------------------------------------------------

def view(settings: Settings) -> list[dict[str, Any]]:
    defaults = {**DEFAULT_LANDING_COLUMNS, **DEFAULT_SCD2_COLUMNS}
    return [{"id": c.id, "name": name(settings, c), "standard_name": defaults.get(c.id, c.id), "group": c.group,
             "type": c.type, "meaning": c.meaning, "layers": [x for x in ("staging", "datalake", "base") if getattr(c, x)],
             "first": c.first, "only": c.only, "can_rename": can_rename(c),
             "earlier": [n for n in settings.earlier_columns.get(c.id, []) if n != name(settings, c)]}
            for c in COLUMNS]


def check_names(settings: Settings, wanted: dict[str, str], specs: Iterable[ObjectSpec],
                older: Iterable[ObjectSpec] = ()) -> dict[str, str]:
    """The names that change, cleaned. Raises when one cannot be used: not a proper column name, used twice, a name
    another standard column has or had, or the name of a source column in an object PRISM has. `older` are earlier
    versions of the specs: the tables still have the columns that a later version left out."""
    unknown = sorted(i for i in wanted if i not in BY_ID or not can_rename(BY_ID[i]))
    if unknown:
        raise StandardColumnError(f"The name of {', '.join(unknown)} cannot be changed")
    changed = {i: n for i, raw in wanted.items() if (n := str(raw or "").strip()) != name(settings, BY_ID[i])}
    for n in changed.values():
        if not SNAKE_CASE.match(n):
            raise StandardColumnError(f"{n!r} is not a column name PRISM can use. Use small letters, digits and "
                                      "underscores, and start with a letter")
        if len(n) > 128:
            raise StandardColumnError("A column name can have at most 128 letters")
    after = {c.id: changed.get(c.id) or name(settings, c) for c in COLUMNS}
    twice = sorted({n for n in after.values() if list(after.values()).count(n) > 1})
    if twice:
        raise StandardColumnError(f"Two standard columns cannot have the same name: {', '.join(twice)}")
    defaults = {**DEFAULT_LANDING_COLUMNS, **DEFAULT_SCD2_COLUMNS}
    for i, n in changed.items():  # loaded tables may still have the other column under that name
        if any(n in (c.id, name(settings, c), defaults.get(c.id), *settings.earlier_columns.get(c.id, []))
               for c in COLUMNS if c.id != i):
            raise StandardColumnError(f"{n} is or was the name of another standard column, and tables may still have "
                                      "it. Choose another name")
    if changed:
        new = set(changed.values())
        for spec in specs:
            hit = sorted({c for c, _ in _taken(settings, spec, after)} & new)
            if hit:
                raise StandardColumnError(f"The object {spec.object} already has a source column named "
                                          f"{', '.join(hit)}. Choose another name")
        for spec in older:
            gone = sorted({c.name for table in (spec, *spec.child_specs()) for c in table.columns} & new)
            if gone:
                raise StandardColumnError(f"The object {spec.object} had a source column named {', '.join(gone)}, and "
                                          "its tables still have it. Choose another name")
    return changed


def apply_names(settings: Settings, changed: dict[str, str]) -> None:
    """Use the new names from now on in this process, and remember the old ones."""
    for i, new in changed.items():
        target = settings.landing_columns if i in settings.landing_columns else settings.scd2_columns
        old = target[i]
        earlier = [n for n in settings.earlier_columns.get(i, []) if n not in (old, new)]
        settings.earlier_columns[i] = [*earlier, old]
        target[i] = new


def mentions(text: str, names: Iterable[str]) -> bool:
    """Whether a text, such as a model's SQL, uses one of these column names as a whole word."""
    found = "|".join(re.escape(n) for n in names)
    return bool(found) and re.search(rf"(?<![A-Za-z0-9_])(?:{found})(?![A-Za-z0-9_])", text) is not None
