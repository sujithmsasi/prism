"""The end of day check (D204): the numbers of the source against the numbers of the datalake, table by table. The tables
of models are checked in day_check_models (D209), and kept and shown here with the others.

Each datalake table gets a row count, and a total for every column its spec names under `day_check`. The answer is one of five
words, and a table that cannot be checked says why. The check only reads: it never changes a table or stops a load.

- A database is asked now, and compared with the current rows of the datalake table.
- For files and change files, the files that landed for the business date are read again. The last row of each key is
  compared with the same key in the datalake.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Iterable, Iterator

import pyarrow as pa
import pyarrow.compute as pc

from prism.core import catalog, jdbc_source, pipeline, sensitive_data, standard_columns, waiting
from prism.core.config import Settings
from prism.core.ledger import Ledger
from prism.core.run_control import RunControl
from prism.core.spec import ObjectSpec
from prism.core.staging import key_hash, type_rows
from prism.core.types import ParseError, parse_type, parse_value

CONTRACT = "prism-day-check/v1"
SAME, DIFFERENT, BEHIND, SOURCE_MOVED, NOT_CHECKED = "same", "different", "behind", "source_moved", "not_checked"
_log = logging.getLogger("prism")
WORDS = {SAME: "Same", DIFFERENT: "Different", BEHIND: "Behind", SOURCE_MOVED: "Source moved", NOT_CHECKED: "Not checked"}
MAX_GROUPS = 200  # one total for each value of a column, up to this many values
MAX_ROWS = 1_000_000  # landed rows read again, or keys compared one by one
MAX_KEYS_KEPT = 20
HISTORY_DAYS = 14
BLANK = "(blank)"
EXPORT_COLUMNS = ("domain", "business_date", "layer", "name", "table", "system", "line", "group", "source", "target",
                  "difference", "word", "table_word", "reason", "engine", "checked_at", "input")
LINE = ("line", "group", "source", "target", "difference", "word", "input")


class CannotCheck(Exception):
    """The table is not checked. The message says why, and what a person can do."""


@dataclass
class Numbers:
    """One side: the rows, and for each column its total by group. The group is None when there is one total."""

    rows: int = 0
    sums: dict[str, dict[str | None, Decimal]] = field(default_factory=dict)

    def add(self, column: str, group: str | None, value: Decimal) -> None:
        groups = self.sums.setdefault(column, {})
        groups[group] = groups.get(group, Decimal(0)) + value

    def one_total(self) -> "Numbers":
        return Numbers(self.rows, {c: {None: sum(g.values(), Decimal(0))} for c, g in self.sums.items()})


@dataclass
class _Plan:
    """What to compare for one object: its totals, the column that splits them, and notes for the person."""

    totals: list[str]
    by: str | None
    notes: list[str] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)  # how each value of `by` is written, for both sides

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)


# One object -------------------------------------------------------------------------------------------------------

def check_object(settings: Settings, spec: ObjectSpec, day: date, engine: str | None = None) -> dict[str, Any]:
    """Check one datalake table for a business date. Without an engine, the one of its last load is used."""
    out = {"kind": "object", "layer": "datalake", "name": spec.object, "table": spec.table_name,
           "system": spec.source.system, "business_date": day.isoformat(), "engine": None, "word": NOT_CHECKED,
           "reason": "", "moved": 0, "keys": None, "lines": []}
    try:
        now = _now(settings, spec, engine)
        out["engine"] = now.lake.engine
        found = _checked(settings, spec, day, now)
    except CannotCheck as exc:
        found = {"reason": str(exc)}
    except Exception:  # noqa: BLE001 - one table must not stop the check of the others
        # The message can hold a value of a row, or the name of a server, so it stays in the log.
        _log.exception("day check of %s.%s", spec.domain, spec.object)
        found = {"reason": "PRISM could not finish this check. See App logs for the error."}
    return {**out, **found}


@dataclass
class _Now:
    """The runs, the table and the place an extract reached, all of one moment."""

    runs: list[dict[str, Any]]
    lake: "_Lake"
    watermark: Any


def _now(settings: Settings, spec: ObjectSpec, engine: str | None) -> _Now:
    """Wait for a load that is running, then note what is there. The check reads that state of the table, so it needs no
    lock while it reads, and a load that starts later changes nothing."""
    with catalog._run_lock:  # noqa: SLF001 - a load holds it from its first step to the record of its run
        runs = sorted(catalog.runs_for(settings, spec), key=lambda r: r.get("started", ""))
        loads = [r for r in runs if _loaded(r)]
        if engine is None and loads:
            engine = next((k for k, v in catalog.ENGINE_NAMES.items() if v == loads[-1].get("engine")), None)
        engine = catalog.resolve_engine(settings, engine)
        here = (catalog.ENGINE_NAMES[engine], "", None)  # a database with no changed rows records no engine
        since = jdbc_source.watermark(settings, spec) if spec.source.connector == "jdbc" else None
        return _Now([r for r in runs if r.get("engine") in here], _Lake(settings, spec, engine), since)


def _loaded(run: dict[str, Any]) -> bool:
    """The rows of this run are in the datalake, also when a later step of it failed."""
    return "datalake" in (run.get("rows") or {})


def _checked(settings: Settings, spec: ObjectSpec, day: date, now: _Now) -> dict[str, Any]:
    connector, system = spec.source.connector, spec.source.system
    if connector not in ("jdbc", "file_csv", "cdc"):
        raise CannotCheck("PRISM cannot compare this kind of source with the datalake yet.")
    if system in ((settings.day_check or {}).get("skip_sources") or []):
        raise CannotCheck(f"Checks on {system} are turned off in the config (day_check.skip_sources).")
    left = [b for b in waiting.batches(settings, spec, catalog.ENGINE_NAMES[now.lake.engine]) if b["etl_business_date"] == day.isoformat()]
    if left:
        return _result(BEHIND, [], [f"{waiting.note(sum(b['rows'] for b in left))} for {day}. Load the waiting rows, then check."])
    if now.lake.table is None:
        raise CannotCheck("This table has no load yet. Run it, then check.")
    side = _database if connector == "jdbc" else _files
    return side(settings, spec, day, now, _plan(settings, spec))


def _plan(settings: Settings, spec: ObjectSpec) -> _Plan:
    if spec.day_check is None:
        return _Plan([], None)
    plan = _Plan(list(spec.day_check.totals), spec.day_check.by)
    for column in spec.day_check.totals:
        action = _action(settings, spec, column)
        if action == "hide":
            plan.totals.remove(column)
            plan.note(f"{column} holds sensitive values, so its total is not shown.")
        elif action == "mask" and plan.by:  # a group can be a single row, and its total is then the value itself
            plan.by = None
            plan.note(f"{column} holds sensitive values, so there is one total for all rows.")
    if plan.by and _action(settings, spec, plan.by) != "keep":
        plan.note(f"{plan.by} holds sensitive values, so there is one total for all rows.")
        plan.by = None
    return plan


def _action(settings: Settings, spec: ObjectSpec, column: str) -> str:
    """keep, mask or hide: what people may see of a column's values (D154)."""
    scheme = sensitive_data.load_scheme(settings)
    label = scheme.stricter(spec.column(column).classification, scheme.label_from_name(column))
    return "keep" if label is None else scheme.action(label)


# Comparing --------------------------------------------------------------------------------------------------------

def _compared(source: Numbers, target: Numbers, plan: _Plan) -> tuple[Numbers, Numbers]:
    """Both sides with the same split. Too many values on one side give one total on both."""
    split = [side for side in (source, target) for g in side.sums.values() if None not in g]
    if plan.by and (len(split) < 2 * len(plan.totals) or any(len(g) > MAX_GROUPS for s in split for g in s.sums.values())):
        plan.note(f"{plan.by} has more than {MAX_GROUPS:,} value{'s' if MAX_GROUPS > 1 else ''}, so there is one "
                          "total for all rows.")
        plan.by = None
        return source.one_total(), target.one_total()
    return source, target


def _lines(spec: ObjectSpec, source: Numbers, target: Numbers, plan: _Plan) -> list[dict[str, Any]]:
    def line(name: str, group: str | None, a: Any, b: Any) -> dict[str, Any]:
        return {"line": name, "group": group, "source": str(a), "target": str(b), "difference": str(b - a),
                "word": SAME if a == b else DIFFERENT}

    out = [line("rows", None, source.rows, target.rows)]
    for column in plan.totals:
        a, b = source.sums.get(column, {}), target.sums.get(column, {})
        for group in sorted({*a, *b}, key=lambda g: g or "") or [None]:
            out.append(line(column, group, *(_rounded(spec, column, s.get(group, Decimal(0))) for s in (a, b))))
    return out


def _rounded(spec: ObjectSpec, column: str, value: Decimal) -> Decimal:
    """A total with the decimals of its column: some databases add decimals as floating point numbers."""
    scale = parse_type(spec.column(column).type)[2] or 0
    return value.quantize(Decimal(1).scaleb(-scale), rounding=ROUND_HALF_UP)


def _all_same(lines: list[dict[str, Any]]) -> bool:
    return all(ln["word"] == SAME for ln in lines)


def _group(spec: ObjectSpec, plan: _Plan, value: Any) -> str | None:
    """The text of a group, the same for a database value and a datalake value. Many databases see eur, EUR and accents
    as one value, so these are one group on both sides."""
    by = plan.by
    if by is None:
        return None
    from prism.connectors.jdbc.extract import to_text

    try:
        value = parse_value(to_text(value), spec.column(by).type)
    except ParseError:
        value = str(value)
    if value is None:
        return BLANK
    plain = "".join(c for c in unicodedata.normalize("NFKD", str(value).casefold()) if not unicodedata.combining(c))
    return plan.names.setdefault(plain, str(value))


def _keys(settings: Settings, spec: ObjectSpec, only_source: list[tuple], only_target: list[tuple], more_source: int = 0,
          more_target: int = 0) -> dict[str, Any]:
    actions = [_action(settings, spec, k) for k in spec.key]

    def text(key: tuple) -> str:
        return " | ".join(BLANK if v is None else "hidden" if a == "hide" else str(sensitive_data.shape(v) if a == "mask" else v)
                          for v, a in zip(key, actions))

    return {"only_source": [text(k) for k in only_source], "only_target": [text(k) for k in only_target],
            "more_source": more_source, "more_target": more_target}


def _rows(n: int) -> str:
    return "1 row" if n == 1 else f"{n:,} rows"


def _key_reasons(keys: dict[str, Any] | None) -> list[str]:
    if not keys:
        return []
    out = []
    for side, where in (("source", "source"), ("target", "datalake")):
        n = len(keys[f"only_{side}"]) + keys[f"more_{side}"]
        if n:
            out.append(f"{_rows(n)} {'is' if n == 1 else 'are'} only in the {where}.")
    return out


def _result(word: str, lines: list[dict[str, Any]], reasons: Iterable[str], keys: dict[str, Any] | None = None,
            moved: int = 0) -> dict[str, Any]:
    return {"word": word, "lines": lines, "reason": " ".join(reasons), "keys": keys, "moved": moved}


# The datalake side ------------------------------------------------------------------------------------------------

class _Lake:
    """Reads one datalake table, a few columns at a time, so the size of the table does not matter for memory."""

    def __init__(self, settings: Settings, spec: ObjectSpec, engine: str):
        self.settings, self.spec, self.engine = settings, spec, engine
        self.current = settings.scd2("is_current")
        # Spark and Python write a time or a yes/no value differently, so such a key is worked out here again.
        self.rehash = any(parse_type(spec.column(k).type)[0] in ("timestamp", "boolean") for k in spec.key)

        from prism.core.query import _Reader  # imports the engines, which the spec pages do not need

        with _Reader(settings, engine) as reader:
            tbl = reader.table("datalake", spec.table_name)
        self.table = tbl if tbl is not None and tbl.current_snapshot() is not None else None  # it stays as it is now

    def batches(self, columns: list[str], *, current: bool = True, only: Any = None) -> Iterator[dict[str, Any]]:
        """The columns, by today's names, as Arrow arrays. `only` is one more filter: a column and its value or values."""
        from pyiceberg.expressions import AlwaysTrue, And, EqualTo, In, IsNull, Or

        stored = {new: old for old, new in
                  standard_columns.arranged(self.settings, "datalake", [f.name for f in self.table.schema().fields])}
        missing = [c for c in columns if c not in stored]
        if missing:
            raise CannotCheck(f"The datalake table does not have {', '.join(missing)} yet. Load again, then check.")
        where = AlwaysTrue()
        if current and self.current in stored:  # without the flag, or with a blank one, a row is current for the loads
            flag = stored[self.current]
            where = Or(EqualTo(flag, self.settings.scd2_flags["current"]), IsNull(flag))
        if only is not None:
            name, value = only
            where = And(where, In(stored[name], value) if isinstance(value, list) else EqualTo(stored[name], value))
        fields = tuple(dict.fromkeys(stored[c] for c in columns))
        for batch in self.table.scan(row_filter=where, selected_fields=fields).to_arrow_batch_reader():
            yield {c: batch.column(batch.schema.get_field_index(stored[c])) for c in columns}

    def _hashes(self, batch: dict[str, Any]) -> pa.Array:
        if not self.rehash:
            return batch["key_hash"].cast(pa.string())
        rows = zip(*(batch[k].to_pylist() for k in self.spec.key))
        return pa.array([key_hash(self.spec, dict(zip(self.spec.key, r))) for r in rows], pa.string())

    @property
    def hash_columns(self) -> list[str]:
        return list(self.spec.key) if self.rehash else ["key_hash"]

    def numbers(self, plan: _Plan, *, keys: Iterable[str] | None = None, without: Iterable[str] | None = None,
                day: date | None = None) -> Numbers:
        """Count and totals of the current rows: only these keys, or all without some. `day` gives every row of a
        business date instead, for a table that keeps each landed row."""
        some = keys if keys is not None else without
        chosen = pa.array(sorted(some), pa.string()) if some is not None else None
        columns = [*plan.totals, *([plan.by] if plan.by else []), *(self.hash_columns if chosen is not None else [])]
        columns = columns or [self.settings.col("batch_id")]  # a count needs one column to read
        only = (self.settings.col("etl_business_date"), day.isoformat()) if day else None
        out = Numbers(sums={c: {} for c in plan.totals})
        for batch in self.batches(list(dict.fromkeys(columns)), current=day is None, only=only):
            arrays = {c: a for c, a in batch.items() if c in plan.totals or c == plan.by}
            mask = None
            if chosen is not None:
                mask = pc.is_in(self._hashes(batch), value_set=chosen)
                mask = mask if keys is not None else pc.invert(mask)
                out.rows += pc.sum(mask).as_py() or 0
            else:
                out.rows += len(next(iter(batch.values())))
            if not plan.totals:
                continue
            table = pa.table({c: a.cast(pa.decimal128(38, parse_type(self.spec.column(c).type)[2] or 0))
                              if c in plan.totals else a for c, a in arrays.items()})
            table = table.filter(mask) if mask is not None else table
            if plan.by is None:
                for c in plan.totals:
                    out.add(c, None, pc.sum(table[c]).as_py() or Decimal(0))
                continue
            # The column that splits can be a total too, so it gets a name of its own here.
            table = table.append_column("_by", table[plan.by])
            for row in table.group_by("_by").aggregate([(c, "sum") for c in plan.totals]).to_pylist():
                for c in plan.totals:
                    out.add(c, _group(self.spec, plan, row["_by"]), row[f"{c}_sum"] or Decimal(0))
        return out

    def hashes(self, among: Iterable[str] | None = None) -> set[str]:
        """The keys of the current rows: all of them, or the ones among these."""
        chosen, out = pa.array(sorted(among), pa.string()) if among is not None else None, set()
        for batch in self.batches(self.hash_columns):
            found = self._hashes(batch)
            out.update((found if chosen is None else found.filter(pc.is_in(found, value_set=chosen))).to_pylist())
        return out

    def key_values(self, hashes: set[str]) -> list[tuple]:
        """The key columns of these current rows, in order."""
        if not hashes:
            return []
        only = None if self.rehash else ("key_hash", sorted(hashes))
        out = []
        for batch in self.batches(list(dict.fromkeys([*self.hash_columns, *self.spec.key])), only=only):
            rows = zip(self._hashes(batch).to_pylist(), *(batch[k].to_pylist() for k in self.spec.key))
            out += [tuple(r) for h, *r in rows if h in hashes]
        return sorted(out, key=lambda k: [(v is None, str(type(v)), v) for v in k])

    def last_changes(self, keys: Iterable[str]) -> dict[str, tuple[Any, bool]]:
        """For change data: the newest place in the change order each key has here, and whether it was a delete."""
        seq, op = self.spec.source.sequence_column, self.settings.col("op_type")
        chosen, out = pa.array(sorted(keys), pa.string()), {}
        for batch in self.batches(list(dict.fromkeys([*self.hash_columns, seq, op])), current=False):
            hashes = self._hashes(batch)
            mask = pc.and_(pc.is_in(hashes, value_set=chosen), pc.is_valid(batch[seq]))
            for h, s, o in zip(*(a.filter(mask).to_pylist() for a in (hashes, batch[seq], batch[op]))):
                if h not in out or s > out[h][0]:
                    out[h] = (s, o == "D")
        return out


# A database -------------------------------------------------------------------------------------------------------

def _database(settings: Settings, spec: ObjectSpec, day: date, now: _Now, plan: _Plan) -> dict[str, Any]:
    from prism.connectors.jdbc.drivers import DbConnectionError
    from prism.connectors.jdbc.extract import connect

    if spec.datalake.history != "scd2":
        raise CannotCheck("This table keeps every row it ever loaded, so its rows cannot be compared with the source.")
    last = max((r["etl_business_date"] for r in now.runs if r.get("etl_business_date")), default=None)
    if last and last > day.isoformat():
        raise CannotCheck(f"This table was loaded for {last} after that day, and a database shows only its numbers of now. "
                          f"Check {last}.")
    if last != day.isoformat():
        raise CannotCheck(f"There is no load for {day} yet." + (f" The last one was for {last}." if last else "")
                          + " Load it, then check.")
    url = jdbc_source.connection_url(settings, jdbc_source.jdbc_system(settings, spec.domain, spec.source.system))
    if not url:
        raise CannotCheck(f"{spec.source.system} has no connection here. Add one on its Connection tab.")
    try:
        with connect(url, settings.root) as conn:
            found = _asked(settings, spec, _Database(conn, spec), now, plan)
    except DbConnectionError as exc:
        raise _no_answer(spec, exc) from exc
    end = [r for r in now.runs if r.get("etl_business_date") == last][-1]
    if not _loaded(end) and end.get("status") != pipeline.SKIPPED:
        found["word"] = DIFFERENT
        found["reason"] = f"The last extract of this day did not load. See Runs for the reason. {found['reason']}".strip()
    return found


def _no_answer(spec: ObjectSpec, exc: Exception) -> CannotCheck:
    """The driver's message can name a server, a folder or a user, so it goes to the log only."""
    _log.warning("day check of %s.%s: the source did not answer: %s", spec.domain, spec.object, exc)
    return CannotCheck(f"The source did not answer. Test the connection of {spec.source.system}, or see App logs for the "
                       "error.")


def _asked(settings: Settings, spec: ObjectSpec, db: "_Database", now: _Now, plan: _Plan) -> dict[str, Any]:
    lake = now.lake
    source = db.numbers(plan)
    if source is None:  # too many values to split by
        source = db.numbers(_Plan(plan.totals, None))
    source, target = _compared(source, lake.numbers(plan), plan)
    lines = _lines(spec, source, target, plan)
    if _all_same(lines):
        return _result(SAME, lines, plan.notes)

    since = now.watermark if spec.source.extract == "incremental" else None
    moved: set[str] = set()
    try:
        moved = db.changed_after(since) if since is not None else moved
    except CannotCheck:
        raise
    except Exception:  # noqa: BLE001 - the numbers differ, so a person must see it
        _log.warning("day check of %s.%s: the changed rows were not read", spec.domain, spec.object, exc_info=True)
        plan.note("PRISM could not read which rows changed after the last load. See App logs for the error.")
    if moved:
        # Leave the rows that changed after the load out on both sides: what differs then is a real difference.
        before = db.numbers(plan, upto=since)
        if before and _all_same(_lines(spec, before, lake.numbers(plan, without=moved), plan)):
            return _result(SOURCE_MOVED, lines, [f"{_rows(len(moved))} changed in the source after the last load. "
                                                 "Load again, then check.", *plan.notes], moved=len(moved))
    keys, twice = None, 0
    if source.rows != target.rows or moved:
        if max(source.rows, target.rows) > MAX_ROWS:
            plan.note(f"There are more than {_rows(MAX_ROWS)}, so the keys were not compared one by one.")
        else:
            try:
                keys, twice = _database_keys(settings, spec, db, lake, moved, since if moved else None)
            except Exception:  # noqa: BLE001 - the difference is found already, so it is still reported
                _log.warning("day check of %s.%s: the keys were not read", spec.domain, spec.object, exc_info=True)
                plan.note("The keys could not be read. See App logs for the error.")
    reasons = _key_reasons(keys)
    if twice:
        reasons.append(f"{_rows(twice)} in the source {'has' if twice == 1 else 'have'} a key that another row has too.")
    if moved:
        reasons.append(f"{_rows(len(moved))} also changed in the source after the last load.")
    if not reasons:
        reasons.append("The number of rows is not the same." if source.rows != target.rows else "A total is not the same.")
    if since is None:
        reasons.append("The source can have changed after the load. Load again, then check.")
    return _result(DIFFERENT, lines, [*reasons, *plan.notes], keys, len(moved))


def _database_keys(settings: Settings, spec: ObjectSpec, db: "_Database", lake: _Lake, moved: set[str],
                   upto: Any) -> tuple[dict[str, Any], int]:
    """The keys only one side has, and how many source rows share a key with another row."""
    here = lake.hashes() - moved
    left, missing, more, twice = set(here), [], 0, 0
    for h, key in db.keys(upto=upto):
        if h in left:
            left.discard(h)
        elif h in here:
            twice += 1
        elif len(missing) < MAX_KEYS_KEPT:
            missing.append(key)
        else:
            more += 1
    shown = set(sorted(left)[:MAX_KEYS_KEPT])
    return _keys(settings, spec, missing, lake.key_values(shown), more, len(left) - len(shown)), twice


class _Database:
    """The source table of a jdbc object: its numbers and keys, typed as the spec types them."""

    def __init__(self, conn: Any, spec: ObjectSpec):
        self.conn, self.spec = conn, spec
        src = spec.source
        self.table = (src.source_schema, src.source_table)
        self.watermark = spec.column(src.watermark_column).source if src.watermark_column else None

    def _ask(self, call: Any, *args: Any, **kw: Any) -> Any:
        try:
            return call(*self.table, *args, **kw)
        except Exception as exc:  # noqa: BLE001 - every driver has its own errors
            raise _no_answer(self.spec, exc) from exc

    def numbers(self, plan: _Plan, upto: Any = None) -> Numbers | None:
        """Count and totals of the table. None when `by` has more values than PRISM lists."""
        columns = [self.spec.column(c) for c in plan.totals]
        rows = self._ask(self.conn.numbers, {c.source: parse_type(c.type)[2] or 0 for c in columns},
                         by=self.spec.column(plan.by).source if plan.by else None,
                         upto=(self.watermark, upto) if upto is not None else None, limit=MAX_GROUPS + 1)
        if plan.by and len(rows) > MAX_GROUPS:
            return None
        out = Numbers(sums={c: {} for c in plan.totals})
        for group, count, *sums in rows:
            out.rows += int(count)
            for c, value in zip(plan.totals, sums):
                out.add(c, _group(self.spec, plan, group), Decimal(str(value)) if value is not None else Decimal(0))
        return out

    def keys(self, after: Any = None, upto: Any = None) -> Iterator[tuple[str, tuple]]:
        from prism.connectors.jdbc.extract import to_text

        columns = [self.spec.column(k) for k in self.spec.key]
        zones = [self.spec.column(c.time_zone_from).source if c.time_zone_from else None for c in columns]
        asked = list(dict.fromkeys([*(c.source for c in columns), *(z for z in zones if z)]))
        where = {"after": (self.watermark, after)} if after is not None else {}
        if upto is not None:
            where["upto"] = (self.watermark, upto)
        for values in self.conn.keys(*self.table, asked, **where):
            row = dict(zip(asked, map(to_text, values)))
            key = tuple(_typed(row[c.source], c.type, (row[z].strip() or None) if z else None) for c, z in zip(columns, zones))
            yield key_hash(self.spec, dict(zip(self.spec.key, key))), key

    def changed_after(self, since: Any) -> set[str]:
        out: set[str] = set()
        for h, _ in self.keys(after=since):
            out.add(h)
            if len(out) > MAX_ROWS:
                raise CannotCheck(f"More than {_rows(MAX_ROWS)} changed in the source after the last load. Load again, "
                                  "then check.")
        return out


def _typed(text: str, type_name: str, zone: str | None) -> Any:
    """A key value as the load types it. One that does not fit its type stays text: no datalake row has that key."""
    try:
        return parse_value(text, type_name, zone)
    except ParseError:
        return text


# Files and change files ------------------------------------------------------------------------------------------

def _files(settings: Settings, spec: ObjectSpec, day: date, now: _Now, plan: _Plan) -> dict[str, Any]:
    def file_of(run: dict[str, Any]) -> tuple[str, str]:
        return run["file"], run["batch_id"][-8:]  # the batch id ends with the start of the file's hash

    today, lake, runs = day.isoformat(), now.lake, now.runs
    full = spec.load_mode == "full_file"
    loaded = [r for r in runs if _loaded(r)]
    last_load = {r["file"]: r["started"] for r in loaded}  # a corrected file often comes with the same name
    failed = {pipeline.SCHEMA_CHANGE, pipeline.TESTS_FAILED, pipeline.FAILED}
    # An empty file of changes says that nothing changed. An empty full file says that the source has no rows.
    failed |= {pipeline.EMPTY} if full else set()
    stopped = list({r["file"]: r for r in runs if r.get("etl_business_date") == today and not _loaded(r)
                    and r.get("status") in failed and last_load.get(r["file"], "") < r["started"]}.values())
    on_day = [r for r in loaded if r.get("etl_business_date") == today]
    if not on_day and not stopped:
        if any(r.get("etl_business_date") == today and r.get("status") == pipeline.EMPTY for r in runs):
            raise CannotCheck(f"The files of {day} had no rows, so there is nothing to compare.")
        last = max((r["etl_business_date"] for r in loaded if r.get("etl_business_date")), default=None)
        raise CannotCheck(f"No new file was loaded for {day}." + (f" The last one was for {last}." if last else ""))
    if full and on_day and loaded[-1] is not on_day[-1]:
        raise CannotCheck(f"A newer full file was loaded for {loaded[-1]['etl_business_date']}. Check that day.")
    reasons = []
    if stopped:
        names = ", ".join(r["file"] for r in stopped)
        reasons.append(f"{'This file' if len(stopped) == 1 else 'These files'} landed but did not load: {names}. "
                       "See Runs for the reason.")
        if full and not on_day:
            return _result(DIFFERENT, [], reasons)

    append = spec.datalake.history == "append"
    if full and not append:
        read = on_day[-1:]
    elif append:
        read = [*on_day, *stopped]
    else:  # a later file can hold a later value of the same key
        read = sorted([*(loaded[loaded.index(on_day[0]):] if on_day else []), *stopped], key=lambda r: r["started"])
    read = list({file_of(r): r for r in read}.values()) if append else read
    if sum((r.get("rows") or {}).get("file", 0) for r in read) > MAX_ROWS:
        raise CannotCheck(f"The landed files have too many rows to read again. The limit is {MAX_ROWS:,}.")
    landed = _Landed(settings, spec, plan)
    for r in read:
        landed.add(_path(settings, spec, *file_of(r)), counts=r.get("etl_business_date") == today)

    if append:
        source, target = _compared(landed.all_rows, lake.numbers(plan, day=day), plan)
        lines = _lines(spec, source, target, plan)
        word = SAME if _all_same(lines) and not stopped else DIFFERENT
        return _result(word, lines, [*reasons, *plan.notes])

    asked = landed.keys()
    if spec.source.connector == "cdc" and not spec.column(spec.source.sequence_column).staging_only:
        landed.leave_out_older(lake.last_changes(asked))
        asked = landed.keys()
    source, target = _compared(landed.numbers(), lake.numbers(plan, keys=None if full else asked), plan)
    lines = _lines(spec, source, target, plan)
    if _all_same(lines) and not stopped:
        return _result(SAME, lines, plan.notes)
    keys = None
    if source.rows != target.rows and target.rows <= MAX_ROWS:
        here = lake.hashes(None if full else asked)
        missing = [landed.last[h].key for h in sorted(landed.current() - here)]
        extra = here - landed.current()
        shown = set(sorted(extra)[:MAX_KEYS_KEPT])
        keys = _keys(settings, spec, missing[:MAX_KEYS_KEPT], lake.key_values(shown),
                     max(0, len(missing) - MAX_KEYS_KEPT), len(extra) - len(shown))
        reasons += _key_reasons(keys)
    return _result(DIFFERENT, lines, [*(reasons or ["A total is not the same."]), *plan.notes], keys)


def _path(settings: Settings, spec: ObjectSpec, name: str, short_hash: str) -> Path:
    """The landed file that a run loaded. A file with the same name can have replaced it, so its content must be the same."""
    from prism.connectors.file_csv import file_sha256

    for path in catalog.landed_files(settings, spec):
        if path.name == name and file_sha256(path).startswith(short_hash):
            return path
    raise CannotCheck(f"The {name} that was loaded is not in landing any more, so it cannot be read again.")


@dataclass
class _Row:
    key: tuple
    order: Any
    deleted: bool
    group: str | None
    values: list[Decimal]
    counts: bool  # its key landed on the day that is checked


class _Landed:
    """The rows of landed files: the last one of each key, in the order the load used."""

    def __init__(self, settings: Settings, spec: ObjectSpec, plan: _Plan):
        self.settings, self.spec, self.plan = settings, spec, plan
        self.last: dict[str, _Row] = {}
        self.all_rows = Numbers(sums={c: {} for c in plan.totals})
        self.order = spec.source.sequence_column if spec.source.connector == "cdc" else None
        needed = {*spec.key, *plan.totals, *([plan.by] if plan.by else []), *([self.order] if self.order else [])}
        needed |= {c.time_zone_from for c in spec.columns if c.name in needed and c.time_zone_from}
        self.slim = spec.model_copy(update={"columns": [c for c in spec.columns if c.name in needed]})

    def add(self, path: Path, counts: bool) -> None:
        from prism.connectors.file_csv import read_file
        from prism.connectors.file_csv.connector import OP_BEFORE_IMAGE

        op = self.settings.col("op_type")
        now = datetime.now(timezone.utc)
        rows = type_rows(self.slim, read_file(self.settings, self.spec, path, "day_check", now, now.date()).rows).rows
        if self.order:
            rows = sorted(rows, key=lambda r: (r.get(self.order) is None, r.get(self.order)))
        for r in rows:
            row = _Row(tuple(r.get(k) for k in self.spec.key), r.get(self.order) if self.order else None, r.get(op) == "D",
                       _group(self.spec, self.plan, r.get(self.plan.by)) if self.plan.by else None,
                       [Decimal(r[c]) if r.get(c) is not None else Decimal(0) for c in self.plan.totals], counts)
            self._sum(self.all_rows, row)  # a table that keeps every row has the before-images too
            if r.get(op) == OP_BEFORE_IMAGE:
                continue
            h = key_hash(self.spec, r)
            old = self.last.get(h)
            if old is not None:
                if row.order is not None and old.order is not None and row.order <= old.order:
                    old.counts = old.counts or counts
                    continue
                row.counts = row.counts or old.counts
            self.last[h] = row

    def _sum(self, out: Numbers, row: _Row) -> None:
        out.rows += 1
        for c, value in zip(self.plan.totals, row.values):
            out.add(c, row.group, value)

    def keys(self) -> set[str]:
        return {h for h, r in self.last.items() if r.counts}

    def current(self) -> set[str]:
        return {h for h, r in self.last.items() if r.counts and not r.deleted}

    def numbers(self) -> Numbers:
        out = Numbers(sums={c: {} for c in self.plan.totals})
        for h in self.current():
            self._sum(out, self.last[h])
        return out

    def leave_out_older(self, newest: dict[str, tuple[Any, bool]]) -> None:
        """The datalake can have a newer change than these files, from a file of an earlier day. The load left the older
        one out, so its values say nothing. A key whose newest change is a delete must still be gone."""
        for h, (order, deleted) in newest.items():
            row = self.last.get(h)
            if row is None or row.order is None or order <= row.order:
                continue
            if deleted:
                row.deleted = True
            else:
                row.counts = False


# A whole domain ----------------------------------------------------------------------------------------------------

def _specs(settings: Settings, domain: str) -> list[ObjectSpec]:
    catalog.load_domain(settings, domain)
    return sorted(catalog.live_specs(settings, domain), key=lambda s: (s.source.system, s.object))


def _head(spec: Any) -> dict[str, Any]:
    """What names a table on the page."""
    if isinstance(spec, ObjectSpec):
        return {"kind": "object", "layer": "datalake", "name": spec.object, "table": spec.table_name,
                "system": spec.source.system}
    return {"kind": "model", "layer": spec.layer, "name": spec.model, "table": spec.table_name, "system": None}


def _is(head: dict[str, Any], only: list[str] | None) -> bool:
    """Whether a table is one of the named ones, each `name` or `layer.name`."""
    return not only or head["name"] in only or f"{head['layer']}.{head['name']}" in only


def check(settings: Settings, domain: str, business_date: date | None = None, only: list[str] | None = None,
          engine: str | None = None) -> dict[str, Any]:
    """Check every table of a domain, or the named ones, keep the results and return the page of that day."""
    from prism.core import day_check_models as models  # it imports this module

    specs = [*_specs(settings, domain), *models.models(settings, domain)]
    unknown = sorted(n for n in set(only or []) if not any(_is(_head(s), [n]) for s in specs))
    if unknown:
        raise catalog.NotFound(f"There is no table named {', '.join(unknown)} in {domain}.")
    day = business_date or datetime.now(timezone.utc).date()
    engine = catalog.resolve_engine(settings, engine) if engine else None
    control = RunControl(settings.warehouse)
    for spec in specs:
        if not _is(_head(spec), only):
            continue
        one, live = (check_object, _is_live) if isinstance(spec, ObjectSpec) else (models.check_model, models.is_live)
        result = one(settings, spec, day, engine)
        result["checked_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with catalog._run_lock:  # noqa: SLF001 - a rename or a delete takes it too
            if live(settings, spec):
                control.save_day_check(domain, result)
    return view(settings, domain, day)


def _is_live(settings: Settings, spec: ObjectSpec) -> bool:
    """False when the object was renamed or deleted while its check ran."""
    try:
        return catalog.load_object(settings, spec.domain, spec.object).table_name == spec.table_name
    except catalog.NotFound:
        return False


def suggested_date(settings: Settings, specs: list[ObjectSpec]) -> date:
    """The last business date that any table was loaded for, else today."""
    tables = {s.table_name for s in specs}
    days = [r["etl_business_date"] for r in Ledger(settings.warehouse).runs()
            if r.get("table") in tables and r.get("etl_business_date")]
    return date.fromisoformat(max(days)) if days else datetime.now(timezone.utc).date()


def view(settings: Settings, domain: str, business_date: date | None = None) -> dict[str, Any]:
    """The kept results of one day, one row for each table, with the word of each of the last 14 days. The tables are in the
    order of the data: the datalake, then the models of base, master and mart."""
    from prism.core.day_check_models import models  # it imports this module

    specs = _specs(settings, domain)
    suggested = suggested_date(settings, specs)
    day = business_date or suggested
    first = day - timedelta(days=HISTORY_DAYS - 1)
    kept = {(r["layer"], r["name"], r["business_date"]): r
            for r in RunControl(settings.warehouse).day_checks(domain, first.isoformat(), day.isoformat())}
    days = [(first + timedelta(days=i)).isoformat() for i in range(HISTORY_DAYS)]
    tables = []
    for s in [*specs, *models(settings, domain)]:
        head = _head(s)
        blank = {**head, "word": None, "reason": "", "moved": 0, "keys": None, "lines": [], "engine": None, "checked_at": None}
        words = [kept.get((head["layer"], head["name"], d), {}) for d in days]
        tables.append({**blank, **{k: v for k, v in words[-1].items() if k in blank},
                       "history": [{"date": d, "word": w.get("word")} for d, w in zip(days, words)]})
    summary = {w: sum(1 for t in tables if t["word"] == w) for w in WORDS}
    return {"domain": domain, "business_date": day.isoformat(), "suggested_date": suggested.isoformat(), "tables": tables,
            "summary": {**summary, "no_check": sum(1 for t in tables if t["word"] is None)},
            "checked_at": max((t["checked_at"] for t in tables if t["checked_at"]), default=None)}


def last_words(settings: Settings, domain: str) -> dict[tuple[str, str], dict[str, str]]:
    """(layer, name) of a table -> the word of its last check and the day it was for."""
    if not (settings.warehouse / "_prism" / "run_control.db").exists():
        return {}
    return {(r["layer"], r["name"]): {"word": r["word"], "date": r["business_date"]}
            for r in RunControl(settings.warehouse).day_checks(domain)}  # oldest first, so the last one stays


def _shown(data: dict[str, Any], only: list[str] | None) -> list[dict[str, Any]]:
    return [t for t in data["tables"] if _is(t, only)]


def has_difference(data: dict[str, Any], only: list[str] | None = None) -> bool:
    return any(t["word"] == DIFFERENT for t in _shown(data, only))


def report_text(data: dict[str, Any], only: list[str] | None = None) -> str:
    """The page as text, for the command line: each table, then the lines that are not the same."""
    out = [f"End of day check of {data['domain']} for {data['business_date']}"]
    for t in _shown(data, only):
        rows = next((ln for ln in t["lines"] if ln["line"] == "rows"), None)
        sides = ("source", "datalake") if t["kind"] == "object" else ("input", "table")
        numbers = f"  {sides[0]} {rows['source']}, {sides[1]} {rows['target']}" if rows else ""
        out.append(f"{WORDS.get(t['word'], 'No check yet'):13} {t['system'] or t['layer']}.{t['name']}{numbers}")
        if t["word"] not in (SAME, None) or t["reason"]:
            out.append(f"{'':14}{t['reason']}")
        for ln in t["lines"]:
            if ln["word"] != SAME:
                name = ln["line"] if ln["line"] == "rows" or t["kind"] == "model" else f"total of {ln['line']}"
                name += f" for {ln['group']}" if ln["group"] else ""
                out.append(f"{'':14}{name}: {sides[0]} {ln['source']}, {sides[1]} {ln['target']}, difference {ln['difference']}")
    return "\n".join(out) + "\n"


# Export ------------------------------------------------------------------------------------------------------------

def export(settings: Settings, domain: str, fmt: str, business_date: date | None = None) -> str:
    """The results of one day for another tool, as `csv` or `json` (contract prism-day-check/v1): a row for each line."""
    data = view(settings, domain, business_date)
    rows = []
    for t in data["tables"]:
        if t["word"] is None:
            continue
        head = {"domain": domain, "business_date": data["business_date"], **{k: t[k] for k in ("layer", "name", "table", "system")}}
        tail = {"table_word": t["word"], "reason": t["reason"], "engine": t["engine"], "checked_at": t["checked_at"]}
        rows += [{**head, **{k: ln.get(k) for k in LINE}, **tail} for ln in t["lines"] or [{"word": t["word"]}]]
    if fmt == "json":
        return json.dumps({"contract": CONTRACT, "domain": domain, "business_date": data["business_date"],
                           "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "lines": rows},
                          indent=2, ensure_ascii=False) + "\n"
    if fmt != "csv":
        raise ValueError(f"{fmt!r} is not an export format. Use csv or json")
    from prism.core.register import _cell

    out = io.StringIO()
    writer = csv.DictWriter(out, EXPORT_COLUMNS, lineterminator="\n")
    writer.writeheader()
    numbers = ("source", "target", "difference")  # -5.00 is a number, never a formula
    writer.writerows({k: (v or "") if k in numbers else _cell(v) for k, v in r.items()} for r in rows)
    return out.getvalue()
