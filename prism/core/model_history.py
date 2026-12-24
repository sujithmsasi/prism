"""History in base and master models (D214): the old versions of a row stay in the table, each with its start and its end.

The SQL of a model gives one row for each key, as always. A run compares these rows with the latest versions:

- a new key gets a first version;
- a changed row gets a new version, and the version before it gets its end;
- a key that the model no longer gives gets an end, when `delete_missing` is on.

A table that keeps versions says so in its property `prism.versions`, so every reader knows it without the spec: a plain read
gives the latest rows, with the columns that a table without versions has. The value is a print of the logic that built the
latest versions. `prism.left-columns` names the columns that only old versions still have a value in, and `prism.version-number`
the column with the number of each version. `prism.keys` says who made the numbers of its keys and links (surrogate_keys.py).

This module holds what does not depend on an engine, and the rows of the local engine. `spark_versions.py` writes the same rows
with a MERGE.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

from prism.core import standard_columns, surrogate_keys
from prism.core.config import Settings
from prism.core.model_spec import BUILTIN_PARAMS, ModelSpec
from prism.core.row_hash import MODEL_COLUMNS, record_hash

PROPERTY = "prism.versions"
LEFT_COLUMNS = "prism.left-columns"
VERSION_NUMBER = "prism.version-number"
KEYS = "prism.keys"  # also of a table without history
SAYS = (PROPERTY, LEFT_COLUMNS, VERSION_NUMBER, KEYS)
IDS = ("effective_from", "effective_to", "is_current")
SINCE = "0.14.0"  # the first LUMEN release that keeps versions, proposed
CAPABILITY = "spec_field:model_history"
TICK = timedelta(milliseconds=1)  # the shortest time a version can last: PRISM's times have milliseconds
CORRECTED = "C"  # what a load does with a row whose latest version gets the new values


class HistoryError(ValueError):
    """The versions cannot be written as the spec asks. The message is safe to show."""


# The table ----------------------------------------------------------------------------------------------------------

def keeps(properties: Mapping[str, str]) -> bool:
    return PROPERTY in properties


def names(settings: Settings) -> tuple[str, str, str]:
    """The names of the start, the end and the mark of the latest version."""
    start, end, latest = (settings.scd2(i) for i in IDS)
    return start, end, latest


def renamed(settings: Settings, columns: Iterable[str]) -> dict[str, str]:
    """History columns that still have an earlier name -> the name in use now (Settings > Standards)."""
    now = names(settings)
    return {old: new for old, new in standard_columns.earlier_names(settings, columns).items() if new in now}


def every_version(settings: Settings, table: pa.Table) -> pa.Table:
    new = renamed(settings, table.column_names)
    return table.rename_columns([new.get(c, c) for c in table.column_names]) if new else table


def is_latest(settings: Settings, flags: Any) -> Any:
    return pc.or_kleene(pc.equal(flags, settings.scd2_flags["current"]), pc.is_null(flags))


def hidden(settings: Settings, columns: Iterable[str], properties: Mapping[str, str]) -> list[str]:
    """The columns that a plain read of the latest rows leaves out."""
    hide = {*names(settings), *filter(None, (properties.get(VERSION_NUMBER), *properties.get(LEFT_COLUMNS, "").split(",")))}
    return [c for c in columns if c in hide]


def latest(settings: Settings, table: pa.Table, properties: Mapping[str, str]) -> pa.Table:
    """The latest rows, with the columns of a table that keeps no versions."""
    table = every_version(settings, table)
    flag = names(settings)[2]
    if flag in table.column_names:
        table = table.filter(is_latest(settings, table[flag]))
    return table.drop_columns(hidden(settings, table.column_names, properties))


def as_versions(settings: Settings, table: pa.Table) -> pa.Table:
    """The rows of a table that keeps no versions yet, each as a latest version. A model that reads every version then runs
    before the first run with history."""
    start, end, flag = names(settings)
    if flag in table.column_names:
        return table
    ts, n = pa.timestamp("us", tz="UTC"), table.num_rows
    since = table["updated_ts"] if "updated_ts" in table.column_names else pa.array([datetime.now(UTC)] * n, ts)
    return table.append_column(start, since).append_column(end, pa.array([settings.scd2_open_end] * n, ts)) \
        .append_column(flag, pa.array([settings.scd2_flags["current"]] * n, pa.string()))


def lake_at(settings: Settings, table: pa.Table, at: datetime) -> pa.Table:
    """A datalake table as it was at a time in the past: a version that started later is not there, and one that ended later is
    still the latest (D217)."""
    start, end, flag = names(settings)
    ts, flags = pa.timestamp("us", tz="UTC"), settings.scd2_flags
    now = pa.scalar(at, ts)
    table = table.filter(pc.less_equal(table[start].cast(ts), now))
    open_ = pc.fill_null(pc.greater(table[end].cast(ts), now), True)
    until = pc.if_else(open_, pa.scalar(settings.scd2_open_end, ts), table[end].cast(ts)).cast(table.schema.field(end).type)
    return table.set_column(table.column_names.index(end), end, until).set_column(
        table.column_names.index(flag), flag, pc.if_else(open_, flags["current"], flags["expired"]))


def fields(settings: Settings) -> list[pa.Field]:
    ts = pa.timestamp("us", tz="UTC")
    return [pa.field(n, t) for n, t in zip(names(settings), (ts, ts, pa.string()))]


def count(settings: Settings, table: Any) -> tuple[int, int | None]:
    """The latest rows and the old versions of an Iceberg table, read with PyIceberg; None for one that keeps no versions."""
    if not keeps(table.properties):
        column = "updated_ts" if "updated_ts" in table.schema().column_names else "*"
        return table.scan(selected_fields=(column,)).count(), None
    flags = every_version(settings, table.scan(selected_fields=(_flag_in(settings, table),)).to_arrow())
    now = pc.sum(is_latest(settings, flags[names(settings)[2]])).as_py() or 0
    return now, len(flags) - now


def _flag_in(settings: Settings, table: Any) -> str:
    """The name the mark of the latest version has in the table: an earlier one until its next run."""
    flag, columns = names(settings)[2], table.schema().column_names
    return flag if flag in columns else next(old for old, new in renamed(settings, columns).items() if new == flag)


def latest_only(settings: Settings, table: Any) -> str:
    """The condition that keeps the latest rows, for the SQL that a person starts with."""
    return f"{_flag_in(settings, table)} = '{settings.scd2_flags['current'].replace(chr(39), chr(39) * 2)}'"


def versions_of(settings: Settings, table: Any, key_hash: str) -> pa.Table:
    """Every version of one row, the latest first, read with PyIceberg."""
    from pyiceberg.expressions import EqualTo

    rows = every_version(settings, table.scan(row_filter=EqualTo("key_hash", key_hash)).to_arrow())
    start = names(settings)[0]
    return rows.sort_by([(start, "descending")]) if start in rows.column_names else rows


# The logic of a model -----------------------------------------------------------------------------------------------

def logic_print(spec: ModelSpec, columns: Mapping[str, str]) -> str:
    """Of what decides the values: the inputs, the SQL, the key and the parameters, and the columns that come out of it (an
    input can get a new one). Not how the table is written, nor a description: a change there is no new logic. `spec` is the model
    as it runs, with the SQL of its surrogate key and its links."""
    own = spec.model_dump(mode="json", include={"inputs", "build", "key", "params"}, exclude_none=True)

    def values_only(part: Any) -> Any:
        if isinstance(part, dict):
            return {k: values_only(v) for k, v in part.items() if k not in ("description", "on_change", "touches")}
        return [values_only(v) for v in part] if isinstance(part, list) else part

    return hashlib.sha256(json.dumps([values_only(own), sorted(columns.items())], sort_keys=True, default=str).encode()).hexdigest()


@dataclass(frozen=True)
class Keep:
    """How one run writes versions."""

    settings: Settings
    now: datetime
    print: str
    starts: str | None  # a column of the model, or None for the time of the run
    not_for: tuple[str, ...]
    corrects_logic: bool
    key: str | None = None  # the surrogate key, which the key of the row decides
    key_is_text: bool = False
    keys: str = ""  # what the table says about its keys (surrogate_keys.says)

    @classmethod
    def of(cls, settings: Settings, spec: ModelSpec, now: datetime, columns: Mapping[str, str], keys: str = "") -> Keep | None:
        """`columns`: the model's columns with their types."""
        if not spec.keeps_history:
            return None
        v = spec.versions
        return cls(settings, now, logic_print(surrogate_keys.with_keys(settings, spec), columns), v.starts if v and v.starts != "run" else None,
                   tuple(v.not_for) if v else (), not v or v.new_logic == "correct", spec.surrogate_key,
                   spec.surrogate_key_type == "text", keys)

    def new_logic(self, before: str | None) -> bool:
        """Whether the latest versions were built by other logic. A table that kept no versions before is not asked."""
        return before is not None and before != self.print

    def correct_all(self, before: str | None) -> bool:
        return self.corrects_logic and self.new_logic(before)

    def tracked(self, business: Iterable[str]) -> list[str]:
        """The columns whose change starts a version."""
        return [c for c in business if c not in self.not_for and c != self.key]

    def looks_closer(self, before: str | None, number: str | None) -> bool:
        """Whether a row can change with no change in the columns that start a version. A model that gets or loses its
        surrogate key changes every row so, also in its first run with history. `number`: the column with the version numbers in
        the table."""
        return before is None or bool(self.not_for) or (bool(self.key or number) and self.new_logic(before))

    @property
    def number(self) -> str | None:
        """The column with the number of each version."""
        return surrogate_keys.version_column(self.key) if self.key else None

    def says(self, extra: Iterable[str]) -> dict[str, str]:
        """What the table says about its versions, beside its rows. `extra`: columns that the model no longer gives."""
        return {PROPERTY: self.print, LEFT_COLUMNS: ",".join(extra), VERSION_NUMBER: self.number or "", KEYS: self.keys}

    # One row of the local engine ------------------------------------------------------------------------------------
    def begin(self, row: Mapping[str, Any], before: datetime | None, ended: datetime | None) -> datetime:
        """When a new version starts: at its own date when that fits after the version before it, else now."""
        at = _time(row.get(self.starts)) if self.starts else None
        if at is not None and at <= self.now and (before is None or at > before) and (ended is None or at >= ended):
            return at
        return max(t for t in (self.now, before and before + TICK, ended) if t is not None)

    def version(self, start: datetime) -> dict[str, Any]:
        return dict(zip(names(self.settings), (start, self.settings.scd2_open_end, self.settings.scd2_flags["current"])))

    def end(self, row: Mapping[str, Any], at: datetime) -> dict[str, Any]:
        start, end, flag = names(self.settings)
        return {**row, "updated_ts": self.now, end: at, flag: self.settings.scd2_flags["expired"]}


def _time(value: Any) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, datetime):
        return datetime(value.year, value.month, value.day, tzinfo=UTC) if isinstance(value, date) else None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def check_columns(settings: Settings, spec: ModelSpec, columns: Mapping[str, str]) -> None:
    """The columns that the settings of the history name are there, and no column has the name of a history column.
    `columns`: the model's columns with their types."""
    if not spec.keeps_history:
        return
    taken = [c for c in columns if c in names(settings)]
    if taken:
        raise HistoryError(f"PRISM adds the column{'s' if len(taken) > 1 else ''} {', '.join(taken)} to a table that keeps "
                           "history. Give this output column another name, or leave it out")
    if spec.versions is None:
        return
    for c in spec.versions.not_for:
        if c not in columns:
            raise HistoryError(f"The model has no column {c}, and Keep history says that a change in it starts no version. "
                               "Correct it there")
    start = spec.versions.starts
    if start != "run" and start not in columns:
        raise HistoryError(f"The model has no column {start}, and Keep history says that a version starts at it. Correct it there")
    if start != "run" and not columns[start].startswith(("date", "timestamp")):
        raise HistoryError(f"A version can start only at a date or a time, and {start} is {columns[start]}. Choose another "
                           "column in Keep history")


# What a run did -----------------------------------------------------------------------------------------------------

@dataclass
class Counts:
    """What a run did to the versions, for its record and its message."""

    latest: int = 0
    old: int = 0
    corrected: int = 0
    new_logic: bool = False

    def record(self) -> dict[str, Any]:
        return {"latest": self.latest, "old": self.old, **({"corrected": self.corrected} if self.corrected else {}),
                **({"new_logic": True} if self.new_logic else {})}

    def said(self) -> str:
        rows = f"{self.latest} latest {_rows(self.latest)} and {self.old} old {'version' if self.old == 1 else 'versions'} in the table."
        if self.new_logic and self.corrected:
            return (f"The logic of the model changed, so {self.corrected} latest {_rows(self.corrected)} got the new values and "
                    f"no new version. If a row really changed, it is counted here too. {rows}")
        if self.corrected:
            return f"{self.corrected} corrected in place, because only columns that start no version changed. {rows}"
        return rows


def _rows(n: int) -> str:
    return "row" if n == 1 else "rows"


# The local engine ---------------------------------------------------------------------------------------------------

@dataclass
class Local:
    """The versions of a model's table on the local engine: what the table has, and what it gets."""

    keep: Keep
    old: pa.Table | None  # every version, or the rows of a table that kept none before
    before: str | None  # the print in the table's property
    business: list[str]
    number: str | None = None  # the column with the version numbers in the table
    counts: Counts = field(default_factory=Counts)

    def __post_init__(self) -> None:
        start, end, flag = names(self.keep.settings)
        if self.old is not None:  # they are worked out again from the start of each version
            self.old = self.old.drop_columns([c for c in {self.number, self.keep.number} if c in self.old.column_names])
        self.closed: list[int] = []  # places in `old`
        self.rows: list[dict[str, Any]] = []  # the latest versions
        self.place: dict[str, int] = {}  # key hash of a latest version -> its place in `old`
        self.ended: dict[str, datetime] = {}
        self.ends: dict[int, datetime] = {}  # place in `old` -> the end it gets
        self.corrected = 0
        self.counts.new_logic = self.keep.correct_all(self.before)
        for n, r in enumerate(self.old.to_pylist() if self.old is not None else []):
            if self.before is None:  # its rows become the latest versions, from when they were last written
                r |= self.keep.version(r["updated_ts"])
            if r[flag] in (None, self.keep.settings.scd2_flags["current"]):
                if self.before is not None and r["key_hash"] in self.place:
                    raise HistoryError(NOT_IN_ORDER)
                self.rows.append(r)
                self.place[r["key_hash"]] = n
            else:
                self.closed.append(n)
                self.ended[r["key_hash"]] = max(r[end], self.ended.get(r["key_hash"], r[end]))
        self.extra = [c for c in (self.old.schema.names if self.old is not None else [])
                      if c not in (*self.business, *MODEL_COLUMNS, start, end, flag)]

    def first(self, row: dict[str, Any]) -> dict[str, Any]:
        return {**row, **self.keep.version(self.keep.begin(row, None, self.ended.get(row["key_hash"])))}

    def same(self, prev: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
        """The row stays the latest version. `row` can have a blank for a column the model no longer gives."""
        kept = {c: prev[c] for c in self.extra} if row.get("record_hash") == prev.get("record_hash") else {}
        return {**row, **kept, **{c: prev[c] for c in names(self.keep.settings)}}

    def changed(self, prev: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
        tracked = self.keep.tracked(self.business)
        if self.counts.new_logic or (self.keep.looks_closer(self.before, self.number) and record_hash(prev, tracked) == record_hash(row, tracked)):
            self.corrected += 1
            return self.same(prev, row)
        at = self.keep.begin(row, prev[names(self.keep.settings)[0]], None)
        self.ends[self.place[row["key_hash"]]] = at
        return {**row, **self.keep.version(at)}

    def gone(self, prev: dict[str, Any]) -> None:
        self.ends[self.place[prev["key_hash"]]] = max(self.keep.now, prev[names(self.keep.settings)[0]] + TICK)

    def table(self, model: pa.Schema, latest_rows: list[dict[str, Any]]) -> pa.Table:
        """The whole table after the run: the old versions, the ones that end now, and the latest ones."""
        ts, history = pa.timestamp("us", tz="UTC"), fields(self.keep.settings)
        extra = [self.old.schema.field(c) for c in self.extra] if self.old is not None else []
        schema = pa.schema([*model, *extra, pa.field("key_hash", pa.string()), pa.field("record_hash", pa.string()),
                            pa.field("created_ts", ts), pa.field("updated_ts", ts), *history])
        rows = pa.Table.from_pylist([{f.name: r.get(f.name) for f in schema} for r in latest_rows], schema=schema)
        self.counts.latest, self.counts.old, self.counts.corrected = len(rows), len(self.closed) + len(self.ends), self.corrected
        if self.old is None or not self.counts.old:
            return self._numbered(rows.drop_columns([f.name for f in extra]))  # no version has a value in them any more
        by_place = {self.place[r["key_hash"]]: r for r in self.rows}
        ended = [self.keep.end(by_place[n], at) for n, at in self.ends.items()]
        stored = pa.schema([*(f for f in self.old.schema if f.name not in {h.name for h in history} | set(MODEL_COLUMNS)),
                            *list(schema)[-7:]])
        old = pa.Table.from_pylist([{f.name: r.get(f.name) for f in stored} for r in ended], schema=stored)
        if self.closed:
            old = pa.concat_tables([self.old.take(self.closed).select(stored.names).cast(stored), old])
        if self.keep.key in old.column_names:
            old = old.drop_columns([self.keep.key])  # it can have the other type
        table = pa.concat_tables([_fit(old, schema), rows])
        check_order(self.keep.settings, table)
        return self._numbered(table)

    def _numbered(self, table: pa.Table) -> pa.Table:
        """With the number of each version, also of the old ones that were written before the model had a surrogate key."""
        if not self.keep.key:
            return table
        hashes, starts = table["key_hash"].to_pylist(), table[names(self.keep.settings)[0]].to_pylist()
        numbers = pa.array(map(surrogate_keys.version_number, hashes, starts), pa.int64())
        keys = pa.array(hashes if self.keep.key_is_text else [surrogate_keys.of_hash(h) for h in hashes])
        at = table.column_names.index(self.keep.key)
        table = table.set_column(at, table.schema.field(at), keys.cast(table.schema.field(at).type))
        return table.add_column(table.column_names.index("key_hash"), self.keep.number, numbers)

    def properties(self, table: pa.Table) -> dict[str, str]:
        return self.keep.says(c for c in self.extra if c in table.column_names)


def _fit(old: pa.Table, schema: pa.Schema) -> pa.Table:
    """Old versions with the columns and the types the table has now."""
    out = []
    for f in schema:
        if f.name not in old.column_names:
            out.append(pa.nulls(len(old), f.type))
            continue
        values = old[f.name]
        if values.type != f.type:
            try:
                if pa.types.is_decimal(f.type) and pa.types.is_integer(values.type):
                    values = values.cast(pa.decimal128(38, f.type.scale))  # Arrow asks for more digits than the values have
                fitted = values.cast(f.type)
                if not pa.types.is_string(values.type) and not fitted.cast(values.type, safe=False).equals(values):
                    raise pa.ArrowInvalid("the value would be rounded or cut")
                values = fitted
            except pa.ArrowException as exc:
                raise HistoryError(f"Column {f.name} is now {f.type}, but was {values.type}. The old versions have a value that "
                                   "does not fit. Nothing is written. Give the column a new name") from exc
        out.append(values)
    return pa.table(out, schema=schema)


def check_order(settings: Settings, table: pa.Table) -> None:
    """One latest version for each key, and no version that ends before it starts."""
    start, end, flag = names(settings)
    current = table.filter(is_latest(settings, table[flag]))
    if pc.count_distinct(current["key_hash"]).as_py() != len(current) or \
            pc.any(pc.less_equal(table[end], table[start])).as_py():
        raise HistoryError(NOT_IN_ORDER)


NOT_IN_ORDER = ("The versions of a key would overlap, or a key would have two latest versions. Nothing is written. Was the table "
                "changed outside PRISM?")


# What a request says -------------------------------------------------------------------------------------------------

# A new base table keeps history unless a person turns it off. A table that is there already keeps the setting it has.
STANDARD = {"base": "Keep every old version"}
ONLY_LATEST = re.compile(r"\b(?:only|just) the (?:latest|newest|current)\b|\b(?:latest|newest|current) (?:row|version|value)s? only\b|"
                         r"\b(?:no|without) history\b", re.I)

# The answers a person can pick on a request, by layer -> the type of a master, and whether history is kept.
ANSWERS: dict[str, dict[str, tuple[str | None, bool]]] = {
    "base": {"Keep every old version": (None, True), "Only the latest row": (None, False)},
    "master": {"Gold master: only the latest row": ("gold", False), "Transaction master: every old version": ("transaction", True),
               "Component master: only the latest row": ("component", False),
               "Component master: every old version": ("component", True)},
}


def said(layer: str, text: str) -> str | None:
    """The answer that the words of a request give already."""
    return next(a for a, (_, history) in ANSWERS[layer].items() if not history) if layer == "base" and ONLY_LATEST.search(text) else None


def answered(settings: Settings, domain: str, data: dict[str, Any], answer: str | None) -> dict[str, Any]:
    """A new model with the history that the person picked on its request, or with the standard of its layer. An answer in other
    words changes nothing: the engineer sets it on the model page."""
    layer = str(data.get("layer"))
    found = ANSWERS.get(layer, {}).get(answer or STANDARD.get(layer, ""))
    if found is None:
        return data
    kind, history = found
    out = {**data, **({"master_type": kind} if kind else {})}
    if not history:
        return out
    load = {"delete_missing": True, **(data.get("load") or {}), "pattern": "merge", "change_detection": "record_hash"}
    out |= {"history": "scd2", "load": load}
    return out | {"versions": {"not_for": proposed(settings, domain, out)["not_for"]}}


# What PRISM proposes ------------------------------------------------------------------------------------------------

def proposed(settings: Settings, domain: str, data: dict[str, Any]) -> dict[str, Any]:
    """`not_for`: the columns that should start no version, because they are only the day of the run, such as the business date.
    Every row would get a new version on each day. `maybe`: those that the day has a part in, such as the age of a payment. A
    change there can also come from the source, so a person decides."""
    try:
        spec = ModelSpec.model_validate({**data, "domain": domain})
    except ValueError:  # half typed: nothing to propose yet
        return {"not_for": [], "maybe": []}
    found = {c: only for c, only in _of_the_day(settings, spec, (spec.model,)).items() if c not in spec.key}
    return {"not_for": [c for c, only in found.items() if only], "maybe": [c for c, only in found.items() if not only]}


def _of_the_day(settings: Settings, spec: ModelSpec, behind: tuple[str, ...]) -> dict[str, bool]:
    """The columns of a model that a parameter of the run or the clock goes into, here or in a model that it reads -> whether
    nothing else does."""
    from prism.core import catalog, lineage, modelling, sql_lineage  # they import this module

    try:
        given = tuple((i.alias, tuple(modelling._input_schema(settings, spec.domain, i).names)) for i in spec.inputs)  # noqa: SLF001
        day = {(i.alias, c): only for i in spec.inputs if i.kind == "model" and i.ref not in behind for c, only in
               _of_the_day(settings, modelling.load_model(settings, spec.domain, i.ref)[0], (*behind, i.ref)).items()}
    except (ValueError, catalog.NotFound):
        return {}
    relation, _ = lineage.model_relation(spec.model_dump_json(include=lineage.BUILD), given)
    # A parameter that the model declares has the same value each day
    moves = {*BUILTIN_PARAMS, sql_lineage.CLOCK} - {p.name for p in spec.params}
    return {c: not made.unknown and all(day.get(leaf) for leaf in made.sources) for c, made in relation.columns.items()
            if made.params & moves or day.keys() & made.sources.keys()} if relation else {}
