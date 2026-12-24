"""Local Iceberg engine: PyIceberg with a SQLite catalog and a local warehouse folder. No Java needed.

Tables: staging.<table> (current batch, and batches that wait), datalake.<table> (SCD2 by standard: every version of every row, partitioned
by load date; or append-only), base.<table> (SCD1 or SCD2 MERGE).
"""

from __future__ import annotations

import os
import shutil
import warnings
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import suppress
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
from pyiceberg.catalog.sql import SqlCatalog
from pyiceberg.exceptions import NamespaceAlreadyExistsError, NoSuchTableError
from pyiceberg.expressions import AlwaysTrue, And, EqualTo, In, IsNull, NotIn, Or
from pyiceberg.io.pyarrow import ArrowScan
from pyiceberg.table.snapshots import Operation
from pyiceberg.types import BooleanType

from prism.connectors.file_csv.connector import OP_BEFORE_IMAGE
from prism.core import change_list, model_history, standard_columns, table_format, waiting
from prism.core.config import Settings
from prism.core.run_log import log
from prism.core.spec import ObjectSpec
from prism.core.staging import effective_time, key_hash
from prism.core.types import arrow_type
from prism.engine.base import FOLLOWED, MergeResult

LAYERS = ("staging", "datalake", "base")
REPLACES = "prism.replaces"  # on the table that takes the place of an older one: the name it gets
TABLE_PROPERTIES = {
    "format-version": str(table_format.DEFAULT),  # PyIceberg cannot write format 3 (D198)
    # Merge-on-read per the platform standard. Spark honours these; PyIceberg writes copy-on-write.
    "write.delete.mode": "merge-on-read",
    "write.update.mode": "merge-on-read",
    "write.merge.mode": "merge-on-read",
}
UTC_TS = pa.timestamp("us", tz="UTC")
OP_DELETE = "D"
LEGACY_SCD2 = {"effective_from": "effective_from", "effective_to": "effective_to", "is_current": "is_current"}

# PyIceberg warns that it falls back to copy-on-write and when an overwrite deletes nothing; both are expected here.
warnings.filterwarnings("ignore", message="Merge on read is not yet supported", category=UserWarning)
warnings.filterwarnings("ignore", message="Delete operation did not match any records", category=UserWarning)


def warehouse_location(path: Path) -> str:
    """Windows: a plain drive path (C:/...), which PyIceberg 0.12+ treats as local. Elsewhere: a file:// URI."""
    if os.name == "nt":
        return path.resolve().as_posix()
    return path.resolve().as_uri()


class TableSchemas:
    """Table layouts shared by every engine: business, landing and SCD2 columns, names from config (D58)."""

    settings: Settings
    # While the past is filled (D217):
    as_of: datetime | None = None  # reads of the datalake give the rows of this time in the past
    from_inputs: bool = False  # a model behind another one is worked out from its inputs, because its table has only the rows of now

    # Schemas ---------------------------------------------------------------------------------
    @property
    def _flag(self) -> dict[str, str]:
        return self.settings.scd2_flags

    def is_current(self, row: dict[str, Any]) -> bool:
        """A current version (rows from before SCD2 have no flag and count as current)."""
        value = row.get(self.settings.scd2("is_current"))
        return value is None or value == self._flag["current"]

    def _version(self, effective: datetime, until: datetime | None, current: bool) -> dict[str, Any]:
        s = self.settings.scd2
        return {s("effective_from"): effective,
                s("effective_to"): until if until is not None else self.settings.scd2_open_end,
                s("is_current"): self._flag["current" if current else "expired"]}

    def schema(self, spec: ObjectSpec, layer: str) -> pa.Schema:
        """A table's layout for every source type and both engines (D182): the key columns, the source columns, then
        PRISM's other standard columns (standard_columns.COLUMNS). Staging has every source column; the datalake and
        base leave out the ones marked staging_only."""
        history = layer != "staging" and (spec.datalake if layer == "datalake" else spec.base).history == "scd2"
        columns = spec.columns if layer == "staging" else spec.in_datalake().columns
        fields = [pa.field(c.name, arrow_type(c.type)) for c in columns]
        fields += [pa.field(standard_columns.name(self.settings, c), arrow_type(c.type))
                   for c in standard_columns.in_layer(layer) if c.only is None or (c.only == "history" and history)]
        by_name = {f.name: f for f in fields}
        if len(by_name) < len(fields):
            raise ValueError(standard_columns.clash(self.settings, spec) or "two columns have the same name")
        return pa.schema([by_name[n] for n in standard_columns.in_order(self.settings, layer, by_name)])


# Row counts by table version (the metadata file a commit writes). Pages that list objects show their row counts;
# scanning every table on every page load reads each data and delete file again, which grows with every run. A
# commit writes a new metadata file, so a count is reused only while the table has not changed (D108).
_COUNTS: dict[tuple[str, str], int] = {}
_COUNTS_MAX = 2048


def _cached_count(tbl, kind: str, scan) -> int:
    where = getattr(tbl, "metadata_location", None)
    if not where:
        return scan()
    key = (where, kind)
    if key not in _COUNTS:
        if len(_COUNTS) >= _COUNTS_MAX:
            _COUNTS.pop(next(iter(_COUNTS)))
        _COUNTS[key] = scan()
    return _COUNTS[key]


class LocalTableCounts(TableSchemas):
    """Row counts for pages, read without the run lock (D125).

    A page that lists objects only reads counts, so it does not wait for a run (a Salesforce pull or a large file can
    hold the run lock for minutes), and it never creates or evolves a table: a missing table counts 0, a table not
    yet evolved to a newer spec is counted as it is. Each table's current metadata file is read from the catalog
    database in one query, so a count already known for that table version costs no table load at all.
    """

    name = "local_iceberg"

    def __init__(self, settings: Settings):
        self.settings = settings
        self._catalog: SqlCatalog | None = None
        self._where: dict[tuple[str, str], str] | None = None

    def close(self) -> None:
        if self._catalog is not None:
            self._catalog.engine.dispose()

    def _locations(self) -> dict[tuple[str, str], str]:
        if self._where is None:
            import sqlite3

            db = self.settings.warehouse / "catalog.db"
            self._where = {}
            if db.exists():
                con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=10)
                try:
                    rows = con.execute("SELECT table_namespace, table_name, metadata_location FROM iceberg_tables "
                                       "WHERE catalog_name = 'prism'").fetchall()
                except sqlite3.Error:
                    rows = []
                finally:
                    con.close()
                self._where = {(ns, name): where for ns, name, where in rows if where}
        return self._where

    def find(self, layer: str, table: str):
        """The table as it is stored, or None when it is not there."""
        if (layer, table) not in self._locations():
            return None
        try:
            return self._load(layer, table)
        except NoSuchTableError:
            return None

    def _load(self, layer: str, table: str):
        if self._catalog is None:
            db = (self.settings.warehouse / "catalog.db").as_posix()
            self._catalog = SqlCatalog("prism", uri=f"sqlite:///{db}",
                                       warehouse=warehouse_location(self.settings.warehouse))
        return self._catalog.load_table(f"{layer}.{table}")

    def _count(self, spec: ObjectSpec, layer: str, kind: str, scan) -> int:
        where = self._locations().get((layer, spec.table_name))
        if where is None:
            return 0  # no table yet: a page does not create one
        key = (where, kind)
        if key in _COUNTS:
            return _COUNTS[key]
        try:
            tbl = self._load(layer, spec.table_name)
        except NoSuchTableError:
            return 0
        return _cached_count(tbl, kind, lambda: scan(tbl))

    def count(self, spec: ObjectSpec, layer: str) -> int:
        col = self.settings.col("batch_id")

        def scan(tbl) -> int:
            fields = (col,) if col in {f.name for f in tbl.schema().fields} else ("*",)
            return tbl.scan(selected_fields=fields).to_arrow().num_rows

        return self._count(spec, layer, "all", scan)

    def count_current(self, spec: ObjectSpec, layer: str = "datalake") -> int:
        name, flag = self.settings.scd2("is_current"), self._flag["current"]

        def scan(tbl) -> int:
            have = [f.name for f in tbl.schema().fields]
            earlier = {new: old for old, new in standard_columns.earlier_names(self.settings, have).items()}
            cur = earlier.get(name, name)  # a page does not evolve the table, so it may still have an earlier name
            if cur not in have:
                return tbl.scan(selected_fields=("*",)).to_arrow().num_rows
            values = tbl.scan(selected_fields=(cur,)).to_arrow().column(cur).to_pylist()
            return sum(1 for v in values if v is None or v == flag)

        return self._count(spec, layer, f"current:{name}={flag}", scan)


class LocalIcebergEngine(TableSchemas):
    name = "local_iceberg"

    def __init__(self, settings: Settings):
        self.settings = settings
        settings.warehouse.mkdir(parents=True, exist_ok=True)
        db = (settings.warehouse / "catalog.db").as_posix()
        self.catalog = SqlCatalog(
            "prism",
            uri=f"sqlite:///{db}",
            warehouse=warehouse_location(settings.warehouse),
        )
        self._said: set[str] = set()  # tables this run said stay in format 2 (D198)
        for ns in LAYERS:
            try:
                self.catalog.create_namespace(ns)
            except NamespaceAlreadyExistsError:
                pass

    def close(self) -> None:
        """Release the catalog's database connections (Windows keeps open files locked)."""
        self.catalog.engine.dispose()

    def _current_filter(self):
        cur = self.settings.scd2("is_current")
        return Or(EqualTo(cur, self._flag["current"]), IsNull(cur))

    def table(self, spec: ObjectSpec, layer: str):
        ident = f"{layer}.{spec.table_name}"
        if layer != "staging" and table_format.wants(spec) and ident not in self._said:
            log(table_format.local_only(ident))
            self._said.add(ident)
        try:
            tbl = self.catalog.load_table(ident)
        except NoSuchTableError:
            tbl = None
        if tbl is not None:
            # A newer spec version may add columns: evolve the table (new columns are null for old rows).
            wanted, before = self.schema(spec, layer), tbl.schema().fields
            have = {f.name for f in before}
            cur = self.settings.scd2("is_current")
            scd2 = (spec.datalake.history if layer == "datalake" else spec.base.history) == "scd2"
            if scd2 and layer != "staging" and cur not in have and LEGACY_SCD2["is_current"] in have \
                    and isinstance(tbl.schema().find_type(LEGACY_SCD2["is_current"]), BooleanType):
                # true/false, so from before D58; a Y/N column of that name is a renamed one (D182)
                return self._rename_scd2_columns(spec, layer, tbl)
            if self._evolve(spec, layer, tbl, wanted):
                tbl = self.catalog.load_table(ident)
                if layer == "datalake" and scd2 and cur not in {f.name for f in before} \
                        and cur not in standard_columns.earlier_names(self.settings, [f.name for f in before]).values():
                    self._datalake_to_scd2(spec, tbl)
            return tbl
        return self._create(spec, layer)

    def _evolve(self, spec: ObjectSpec | None, layer: str, tbl, wanted: pa.Schema) -> bool:
        """Bring a table made earlier to today's layout: earlier names of standard columns renamed, new columns added,
        and every column in its standard place (D182). Only the table's schema changes, never its files."""
        now = [f.name for f in tbl.schema().fields]
        old = standard_columns.earlier_names(self.settings, now, [c.name for c in spec.columns] if spec else ())
        named = [old.get(n, n) for n in now]
        full = named + [f.name for f in wanted if f.name not in named]
        order = standard_columns.in_order(self.settings, layer, full)
        if order == now:
            return False
        if old:
            with tbl.update_schema() as update:
                for name, new in old.items():
                    update.rename_column(name, new)
            tbl.refresh()
        if full != named:
            with tbl.update_schema() as update:
                update.union_by_name(wanted)
            tbl.refresh()
        steps = standard_columns.moves(full, order)
        if steps:
            with tbl.update_schema() as update:
                for name, after in steps:
                    if after is None:
                        update.move_first(name)
                    else:
                        update.move_after(name, after)
        return True

    def _create(self, spec: ObjectSpec, layer: str):
        tbl = self.catalog.create_table(f"{layer}.{spec.table_name}", schema=self.schema(spec, layer),
                                        properties=TABLE_PROPERTIES)
        if layer == "datalake":
            with tbl.update_spec() as update:
                update.add_identity("load_date")
        return tbl

    def _rename_scd2_columns(self, spec: ObjectSpec, layer: str, tbl):
        """A table written with the earlier SCD2 names (effective_from, effective_to, is_current true/false) is
        rewritten once with the configured names and flag values (D58)."""
        rows = tbl.scan().to_arrow().to_pylist()
        out = []
        for r in rows:
            current = r.pop(LEGACY_SCD2["is_current"], None) is not False
            start = r.pop(LEGACY_SCD2["effective_from"], None) or r.get("created_ts") or r.get(self.settings.col("load_timestamp"))
            until = r.pop(LEGACY_SCD2["effective_to"], None)
            out.append({**r, **self._version(start, until, current)})
        self.catalog.drop_table(f"{layer}.{spec.table_name}")
        new = self._create(spec, layer)
        if out:
            new.append(self._arrow(spec, layer, out))
        return self.catalog.load_table(f"{layer}.{spec.table_name}")

    def _arrow(self, spec: ObjectSpec, layer: str, rows: list[dict[str, Any]]) -> pa.Table:
        schema = self.schema(spec, layer)
        return pa.Table.from_pylist([{f.name: r.get(f.name) for f in schema} for r in rows], schema=schema)

    def _arrow_kept(self, spec: ObjectSpec, layer: str, tbl, kept: list[dict[str, Any]],
                    new: list[dict[str, Any]]) -> pa.Table:
        """`kept` rows were read from the table and go back, closed; `new` rows come from this batch. A column that is
        in the table but no longer in the spec's layout keeps its value in the kept rows, and is blank in the new ones
        (D182)."""
        if not kept:
            return self._arrow(spec, layer, new)
        schema = self.schema(spec, layer)
        for f in tbl.schema().as_arrow():
            if f.name not in schema.names:
                schema = schema.append(pa.field(f.name, f.type))
        old = pa.Table.from_pylist([{f.name: r.get(f.name) for f in schema} for r in kept], schema=schema)
        return pa.concat_tables([old, self._arrow(spec, layer, new)], promote_options="default") if new else old

    # Layers ----------------------------------------------------------------------------------
    staging_snapshot = None  # a waiting batch is found by its id

    def write_staging(self, spec: ObjectSpec, rows: list[dict[str, Any]]) -> int:
        """Staging holds the current batch, and the batches that wait for the datalake load (D212)."""
        tbl = self.table(spec, "staging")
        kept = [b["batch_id"] for b in waiting.batches(self.settings, spec, self.name)]
        others = NotIn(self.settings.col("batch_id"), kept) if kept else AlwaysTrue()
        tbl.overwrite(self._arrow(spec, "staging", rows), overwrite_filter=others)
        return len(rows)

    def _staged(self, spec: ObjectSpec, batch: dict[str, Any]) -> pa.Table:
        """The rows of a waiting batch, in the order of its file. It changes nothing in the table."""
        tbl = self._found("staging", spec.table_name)
        if tbl is None:
            return self.schema(spec, "staging").empty_table()
        names = [f.name for f in tbl.schema().fields]
        old = standard_columns.earlier_names(self.settings, names, [c.name for c in spec.columns])  # no load since a new name (D182)
        column = next((name for name, new in old.items() if new == self.settings.col("batch_id")), self.settings.col("batch_id"))
        one = EqualTo(column, batch["batch_id"])
        return standard_columns.arrange(self.settings, "staging", tbl.scan(row_filter=one).to_arrow())

    def staged_rows(self, spec: ObjectSpec, batch: dict[str, Any]) -> list[dict[str, Any]]:
        return self._staged(spec, batch).to_pylist()

    def live_parts(self, spec: ObjectSpec, batches: list[dict[str, Any]]) -> tuple[pa.Table, pa.Table, bool]:
        """For a live mart: the datalake table, the rows of these waiting batches with their key and their place, and if some
        datalake rows have no current flag (D212)."""
        lake = self.load_arrow("datalake", spec.table_name)
        parts = []
        for n, batch in enumerate(batches, 1):
            rows = self._staged(spec, batch)
            if len(rows) != batch["rows"]:
                raise waiting.RowsGone(batch, f"staging.{spec.table_name}")
            keys = pa.array([key_hash(spec, r) for r in rows.select(spec.key).to_pylist()], pa.string())
            for name, values in (("key_hash", keys), (waiting.BATCH_NO, pa.array([n] * len(rows), pa.int32())),
                                 (waiting.ROW_NO, pa.array(range(1, len(rows) + 1), pa.int32()))):
                rows = rows.append_column(name, values)
            parts.append(rows)
        lake = self.schema(spec, "datalake").empty_table() if lake is None else lake
        flag = self.settings.scd2("is_current")
        return lake, pa.concat_tables(parts), flag in lake.column_names and lake[flag].null_count > 0

    def append_datalake(self, spec: ObjectSpec, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return  # an empty save would have no change list
        tbl = self.table(spec, "datalake")
        ts_col = self.settings.col("load_timestamp")
        enriched = [{**r, "key_hash": key_hash(spec, r), "load_date": r[ts_col].date()} for r in rows]
        listed = {}
        if spec.datalake.change_list:
            after = {r["key_hash"]: r for r in enriched}
            listed = self._list_changes(spec, tbl, change_list.Load.of(self.settings, rows[0]), rows[0][ts_col],
                                        lambda: self._net_changes(spec, tbl, {}, after))
        tbl.append(self._arrow(spec, "datalake", enriched), snapshot_properties=listed)

    # Change list (D187) ----------------------------------------------------------------------
    def _change_table(self, ident: str, spec: ObjectSpec | None):
        wanted = change_list.schema(self.settings, spec)
        try:
            tbl = self.catalog.load_table(ident)
        except NoSuchTableError:
            tbl = self.catalog.create_table(ident, schema=wanted, properties=TABLE_PROPERTIES)
            with tbl.update_spec() as update:
                update.add_identity("load_date")
            return tbl
        return self.catalog.load_table(ident) if self._evolve(spec, "datalake", tbl, wanted) else tbl

    def _list_changes(self, spec: ObjectSpec, lake, load: change_list.Load, now: datetime,
                      changes: Callable[[], list[dict[str, Any]]]) -> dict[str, str]:
        """Write the change list of the datalake save that comes next. Returns the properties that save must carry."""
        if not spec.datalake.change_list:
            return {}
        everything = change_list.starts_over(self._last_save(lake), now)
        rows = [{"change_type": change_list.ALL}] if everything else changes()
        return self._save_list(f"datalake.{change_list.table_name(spec.table_name)}", spec, load, now, everything, rows)

    def _save_list(self, ident: str, spec: ObjectSpec | None, load: change_list.Load, now: datetime, everything: bool,
                   rows: list[dict[str, Any]]) -> dict[str, str]:
        tbl = self._change_table(ident, spec)
        tbl.append(change_list.rows_of(self.settings, spec, load, rows))
        return change_list.save_properties(tbl.current_snapshot().snapshot_id, everything, now)

    def _list_model_changes(self, layer: str, name: str, columns: list[str], load: change_list.Load,
                            changes: list[dict[str, Any]]) -> dict[str, str]:
        """The same for a model's table (D196). `columns` are the ones it gets now."""
        tbl = self._found(layer, name)
        fits = tbl is not None and [f.name for f in tbl.schema().fields] == columns
        last = self._last_save(tbl) if fits else None
        everything = change_list.starts_over(last, load.at)
        if not changes and not everything:
            return change_list.same_place(last)
        return self._save_list(f"{layer}.{change_list.table_name(name)}", None, load, load.at, everything,
                               [{"change_type": change_list.ALL}] if everything else changes)

    @staticmethod
    def _last_save(tbl) -> dict[str, str] | None:
        """The summary of the latest save that changed rows; one that only rewrote files is passed over."""
        snap = tbl.current_snapshot()
        while snap is not None and snap.summary is not None and snap.summary.operation == Operation.REPLACE:
            snap = tbl.snapshot_by_id(snap.parent_snapshot_id) if snap.parent_snapshot_id is not None else None
        return dict(snap.summary.additional_properties) if snap is not None and snap.summary is not None else None

    def _net_changes(self, spec: ObjectSpec, tbl, before: dict[str, dict[str, Any]],
                     after: dict[str, dict[str, Any] | None]) -> list[dict[str, Any]]:
        blank = change_list.left_out_columns(spec, [f.name for f in tbl.schema().fields],
                                             self.schema(spec, "datalake").names)
        return change_list.net_changes(spec, {c.name: arrow_type(c.type) for c in spec.columns}, before, after, blank)

    def effective_time(self, spec: ObjectSpec, row: dict[str, Any], now: datetime) -> datetime:
        return effective_time(self.settings, spec, row, now)

    def _changes(self, spec: ObjectSpec, rows: list[dict[str, Any]]) -> tuple[dict[str, list[dict[str, Any]]], int]:
        """Changes per null-safe key. CDC: every change in sequence order, so each becomes a version.
        Other sources: the last row for a key, exact duplicates in the file skipped."""
        if spec.source.connector != "cdc":
            incoming, skipped = self._incoming(spec, rows)
            return {k: [r] for k, r in incoming.items()}, skipped
        seq = spec.source.sequence_column
        out: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in rows:
            k = key_hash(spec, r)
            out[k].append({**r, "key_hash": k})
        for items in out.values():
            items.sort(key=lambda r: (r.get(seq) is None, r.get(seq)))
        return dict(out), 0

    def merge_datalake(self, spec: ObjectSpec, rows: list[dict[str, Any]], now: datetime) -> MergeResult:
        """Write a batch to the datalake. SCD2 (the standard): new keys and changed rows become new current
        versions and the version they replace is closed (record_expiration_date = the new version's
        record_effective_date, latest_row_indicator N); a row equal to the current version is skipped, so
        reprocessing adds nothing. A delete (op_type D) closes the current version and is kept as a closed
        version itself (the tombstone). CDC changes apply in sequence order and a change at or below the sequence of
        the current version, or of the delete when the key has none, is skipped; before-images are skipped. A
        full-file object closes the current version of every key missing from the file. Append: every row is
        written."""
        if rows and waiting.in_datalake(self.settings, self, spec, rows[0][self.settings.col("batch_id")]):
            return MergeResult(inserted=0, updated=0, skipped=len(rows))
        if spec.datalake.history == "append":
            self.append_datalake(spec, rows)
            return MergeResult(inserted=len(rows), updated=0, skipped=0)
        if spec.datalake.history != "scd2":
            raise NotImplementedError(f"datalake history {spec.datalake.history!r} is not supported by the local engine")
        rh, ts_col, op = (self.settings.col(n) for n in ("record_hash", "load_timestamp", "op_type"))
        s = self.settings.scd2
        seq = spec.source.sequence_column if spec.source.connector == "cdc" else None
        tbl = self.table(spec, "datalake")
        changes, skipped = self._changes(spec, rows)
        full = spec.load_mode == "full_file"
        current: dict[str, dict[str, Any]] = {}
        if full and rows:
            found = tbl.scan(row_filter=self._current_filter()).to_arrow()
            current = {e["key_hash"]: e for e in found.to_pylist()}
        elif changes:
            found = tbl.scan(row_filter=And(In("key_hash", list(changes)), self._current_filter())).to_arrow()
            current = {e["key_hash"]: e for e in found.to_pylist()}

        gone = self._last_deletes(spec, [k for k in changes if k not in current]) if seq else {}

        inserted = updated = deleted = 0
        closed: list[dict[str, Any]] = []
        versions: list[dict[str, Any]] = []
        replaced: set[str] = set()
        after: dict[str, dict[str, Any] | None] = {}  # what the batch leaves of each key it touched

        def close(state: dict[str, Any], key: str, until: datetime) -> None:
            if state is current.get(key):  # the version in the table: rewrite it closed
                closed.append({**state, s("effective_to"): until, s("is_current"): self._flag["expired"]})
                replaced.add(key)
            else:  # a version made earlier in this batch
                state.update({s("effective_to"): until, s("is_current"): self._flag["expired"]})

        for k, items in changes.items():
            state = current.get(k)
            for r in items:
                if r.get(op) == OP_BEFORE_IMAGE:
                    skipped += 1
                    continue
                known = (state.get(seq) if state is not None else gone.get(k)) if seq else None
                if known is not None and r.get(seq) is not None and r[seq] <= known:
                    skipped += 1  # already applied (reprocess) or out of order
                    continue
                eff = self.effective_time(spec, r, now)
                if r.get(op) == OP_DELETE:
                    if state is None:
                        skipped += 1
                        continue
                    close(state, k, eff)
                    versions.append({**r, "load_date": r[ts_col].date(), **self._version(eff, eff, False)})
                    updated += 1
                    deleted += 1
                    state = after[k] = None
                    continue
                if state is not None and state[rh] == r[rh]:
                    skipped += 1
                    continue
                new = {**r, "load_date": r[ts_col].date(), **self._version(eff, None, True)}
                if state is not None:
                    close(state, k, eff)
                    updated += 1
                else:
                    inserted += 1
                versions.append(new)
                state = after[k] = new

        if full and rows:
            gone_at = self.effective_time(spec, rows[0], now) if spec.datalake.effective_date in (
                "business_date", "file_name") else now
            for k, old in current.items():
                if k not in changes:
                    close(old, k, gone_at)
                    after[k] = None
                    deleted += 1

        if versions or closed:
            listed = self._list_changes(spec, tbl, change_list.Load.of(self.settings, rows[0]), now,
                                        lambda: self._net_changes(spec, tbl, current, after))
            with tbl.transaction() as tx:
                if replaced:
                    tx.delete(And(In("key_hash", sorted(replaced)), self._current_filter()), snapshot_properties=listed)
                tx.append(self._arrow_kept(spec, "datalake", tbl, closed, versions), snapshot_properties=listed)
        return MergeResult(inserted=inserted, updated=updated, skipped=skipped, deleted=deleted)

    def close_missing_keys(self, spec: ObjectSpec, keys: set[str], now: datetime, business_date=None,
                           batch_id: str | None = None) -> int:
        """After the last part of a chunked full snapshot (D69): close the current datalake version of every key
        that was in none of the parts, like merge_datalake does for one full file. Returns the number closed."""
        s = self.settings.scd2
        tbl, before = self.table(spec, "datalake"), self.datalake_save(spec)
        current = tbl.scan(row_filter=self._current_filter()).to_arrow().to_pylist()
        gone = [r for r in current if r["key_hash"] not in keys]
        if not gone:
            self.match_base(spec, now, before, closes=True)
            return 0
        at = datetime.combine(business_date, time(), timezone.utc) if (
            business_date and spec.datalake.effective_date == "business_date") else now
        closed = [{**r, s("effective_to"): at, s("is_current"): self._flag["expired"]} for r in gone]
        listed = self._list_changes(spec, tbl, change_list.Load(batch_id, now, business_date), now,
                                    lambda: change_list.gone(spec, gone))
        with tbl.transaction() as tx:
            tx.delete(And(In("key_hash", sorted({r["key_hash"] for r in gone})), self._current_filter()),
                      snapshot_properties=listed)
            tx.append(self._arrow_kept(spec, "datalake", tbl, closed, []), snapshot_properties=listed)
        self.match_base(spec, now, before, closes=True)
        return len(gone)

    def close_rows(self, spec: ObjectSpec, column: str, values: dict[str, datetime], keep: set[str],
                   load: change_list.Load | None = None) -> int:
        """Close the current datalake versions whose `column` is in `values`, at the time given there, except the keys
        in `keep` (D178): list items a JSON record no longer has, or every row of a record that is gone. `load` is for
        the change list. Returns the number closed."""
        if not values:
            return 0
        s = self.settings.scd2
        tbl, before = self.table(spec, "datalake"), self.datalake_save(spec)
        keys = tbl.scan(row_filter=And(In(column, sorted(values)), self._current_filter()),
                        selected_fields=("key_hash",)).to_arrow()["key_hash"].to_pylist()
        gone_keys = sorted(set(keys) - keep)
        if not gone_keys:
            self.match_base(spec, load.at if load else datetime.now(timezone.utc), before, closes=True)
            return 0  # mostly so: whole rows are read only when some of them close
        gone = tbl.scan(row_filter=And(In("key_hash", gone_keys), self._current_filter())).to_arrow().to_pylist()
        closed = [{**r, s("effective_to"): values[r[column]], s("is_current"): self._flag["expired"]} for r in gone]
        load = load or change_list.Load(None, datetime.now(timezone.utc), None)
        listed = self._list_changes(spec, tbl, load, load.at, lambda: change_list.gone(spec, gone))
        with tbl.transaction() as tx:
            tx.delete(And(In("key_hash", gone_keys), self._current_filter()), snapshot_properties=listed)
            tx.append(self._arrow_kept(spec, "datalake", tbl, closed, []), snapshot_properties=listed)
        self.match_base(spec, load.at, before, closes=True)
        return len(gone)

    def datalake_save(self, spec: ObjectSpec) -> int | None:
        snap = self.table(spec, "datalake").current_snapshot()
        return snap.snapshot_id if snap is not None else None

    def _followed(self, spec: ObjectSpec) -> str | None:
        return self.table(spec, "base").properties.get(FOLLOWED)

    def match_base(self, spec: ObjectSpec, now: datetime, before: int | None = None, *, closes: bool = False) -> int:
        """The 1:1 base table follows the current rows of the datalake. A row that the datalake closed ends in a base with
        history (D214): change files have a delete row, but a full file or extract has none. A row that base does not have,
        because it was off then, is copied (D215).
        `before` is the save of the datalake before this load. Base remembers the save that it last followed. When the two are
        the same, it has all rows, and the tables are not compared. `closes`: the load may have closed rows with no delete row.
        Returns the number of rows that were copied."""
        if not spec.base.enabled or spec.datalake.history != "scd2":
            return 0
        level = before is not None and self._followed(spec) == str(before)
        copied = 0
        if not level or (closes and spec.base.history == "scd2"):
            copied = self._compare_base(spec, now, copy=not level)
        if (save := str(self.datalake_save(spec))) != self._followed(spec):
            with self.table(spec, "base").transaction() as tx:
                tx.set_properties({FOLLOWED: save})
        return copied

    def _compare_base(self, spec: ObjectSpec, now: datetime, copy: bool) -> int:
        rh, scd2 = self.settings.col("record_hash"), spec.base.history == "scd2"

        def hashes(layer: str, latest: bool) -> pa.Table:
            found = self.table(spec, layer).scan(selected_fields=("key_hash", rh),
                                                 **({"row_filter": self._current_filter()} if latest else {})).to_arrow()
            return pa.table({"key_hash": found["key_hash"].cast(pa.string()),
                             "hash": pc.fill_null(found[rh].cast(pa.string()), "")})

        lake, base = hashes("datalake", True), hashes("base", scd2)
        gone = base.filter(pc.invert(pc.is_in(base["key_hash"], lake["key_hash"])))["key_hash"]
        if scd2:
            self._close_in_base(spec, gone, now)
        if not copy:
            return 0
        behind = lake.join(base, ["key_hash", "hash"], join_type="left anti")["key_hash"]
        incoming: dict[str, dict[str, Any]] = {}
        if len(behind):
            rows = self.table(spec, "datalake").scan(row_filter=self._current_filter()).to_arrow()
            incoming = {r["key_hash"]: r for r in rows.filter(pc.is_in(rows["key_hash"], behind)).to_pylist()}
        if not scd2 and len(gone):  # deleted while base was off
            incoming |= {k: {"key_hash": k, self.settings.col("op_type"): OP_DELETE} for k in self._deleted(spec, gone)}
        if incoming:
            self._write_base(spec, incoming, now)
            log(f"Base: rows that the datalake had already: {len(behind)} copied, {len(incoming) - len(behind)} removed")
        return len(behind)

    def _deleted(self, spec: ObjectSpec, keys: pa.ChunkedArray) -> list[str]:
        """The keys whose last row in the datalake is a delete. The others closed because a full file did not have them."""
        ts, op = self.settings.col("load_timestamp"), self.settings.col("op_type")
        rows = self.table(spec, "datalake").scan(selected_fields=("key_hash", ts, op)).to_arrow()
        last: dict[str, tuple] = {}
        for r in rows.filter(pc.is_in(rows["key_hash"].cast(pa.string()), keys)).to_pylist():
            last[r["key_hash"]] = max(last.get(r["key_hash"], (r[ts], False)), (r[ts], r[op] == OP_DELETE))
        return [k for k, (_, deleted) in last.items() if deleted]

    def _close_in_base(self, spec: ObjectSpec, keys: pa.ChunkedArray, now: datetime) -> None:
        if not len(keys):
            return
        tbl = self.table(spec, "base")
        latest = tbl.scan(row_filter=self._current_filter()).to_arrow()
        gone = latest.filter(pc.is_in(latest["key_hash"], keys)).to_pylist()
        with tbl.transaction() as tx:
            tx.delete(And(In("key_hash", sorted({r["key_hash"] for r in gone})), self._current_filter()))
            tx.append(self._arrow_kept(spec, "base", tbl, [self._ended(r, now) for r in gone], []))
        log(f"Base: closed {len(gone)} rows that the datalake closed")

    def _ended(self, row: dict[str, Any], now: datetime) -> dict[str, Any]:
        """A base row that is no longer the latest one."""
        s = self.settings.scd2
        return {**row, "updated_ts": now, s("effective_from"): row.get(s("effective_from")) or row.get("created_ts"),
                s("effective_to"): now, s("is_current"): self._flag["expired"]}

    def current_keys(self, spec: ObjectSpec) -> list[str]:
        """key_hash of every current datalake row."""
        return self.table(spec, "datalake").scan(row_filter=self._current_filter(),
                                                 selected_fields=("key_hash",)).to_arrow()["key_hash"].to_pylist()

    def _datalake_to_scd2(self, spec: ObjectSpec, tbl) -> None:
        """Convert an append-only datalake table to SCD2 in place: per key, rows in load order, repeats of the
        same record hash dropped, each version valid until the next one loaded."""
        rows = tbl.scan().to_arrow().to_pylist()
        if not rows:
            return
        rh, ts_col = self.settings.col("record_hash"), self.settings.col("load_timestamp")
        by_key: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in rows:
            by_key[key_hash(spec, r)].append(r)
        out = []
        for k, found in by_key.items():
            found.sort(key=lambda r: r[ts_col])
            kept: list[dict[str, Any]] = []
            for r in found:
                if not kept or kept[-1][rh] != r[rh]:
                    kept.append(r)
            for i, r in enumerate(kept):
                until = kept[i + 1][ts_col] if i + 1 < len(kept) else None
                out.append({**r, "key_hash": k, **self._version(r[ts_col], until, until is None)})
        tbl.overwrite(self._arrow_kept(spec, "datalake", tbl, out, []))

    def count_datalake_batch(self, spec: ObjectSpec, batch_id: str) -> int:
        tbl = self.table(spec, "datalake")
        return tbl.scan(row_filter=EqualTo(self.settings.col("batch_id"), batch_id),
                        selected_fields=(self.settings.col("batch_id"),)).to_arrow().num_rows

    def _incoming(self, spec: ObjectSpec, rows: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], int]:
        """Rows by null-safe key; the last row for a key wins, exact duplicates in the file are skipped."""
        rh = self.settings.col("record_hash")
        incoming: dict[str, dict[str, Any]] = {}
        skipped = 0
        for r in rows:
            k = key_hash(spec, r)
            if k in incoming and incoming[k][rh] == r[rh] and spec.base.dedupe == "exact_duplicates":
                skipped += 1
                continue
            incoming[k] = {**r, "key_hash": k}
        return incoming, skipped

    def _last_deletes(self, spec: ObjectSpec, keys: list[str]) -> dict[str, Any]:
        """For each of these keys that the datalake has a delete of: the sequence of the delete loaded last (D205)."""
        if not keys:
            return {}
        seq, ts = spec.source.sequence_column, self.settings.col("load_timestamp")
        found = self.table(spec, "datalake").scan(
            row_filter=And(In("key_hash", keys), EqualTo(self.settings.col("op_type"), OP_DELETE)),
            selected_fields=("key_hash", ts, seq)).to_arrow().to_pylist()
        found.sort(key=lambda r: (r[ts], r[seq] is not None, r[seq]))
        return {r["key_hash"]: r[seq] for r in found}

    def _base_incoming(self, spec: ObjectSpec, rows: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], int]:
        """The row of each key that base takes, and the rows already counted as skipped. For change files base is a copy
        of the datalake, which has this batch already (D205): for each key of the batch, the row that is current there,
        or a delete when there is none."""
        if spec.source.connector != "cdc":
            return self._incoming(spec, rows)
        op = self.settings.col("op_type")
        changes = {k: [r for r in items if r.get(op) != OP_BEFORE_IMAGE]
                   for k, items in self._changes(spec, rows)[0].items()}
        if spec.datalake.history == "append":  # it has no current row: the last change of the file counts
            incoming = {k: items[-1] for k, items in changes.items() if items}
        else:
            touched = And(In("key_hash", list(changes)), self._current_filter())
            found = self.table(spec, "datalake").scan(row_filter=touched).to_arrow().to_pylist() if changes else []
            incoming = {k: {"key_hash": k, op: OP_DELETE} for k in changes} | {r["key_hash"]: r for r in found}
        return incoming, 0

    @staticmethod
    def _superseded(spec: ObjectSpec, rows: list[dict[str, Any]], accounted: int) -> int:
        """CDC: before-images and changes replaced by a later change to the same key in the batch count as
        skipped in base, so datalake rows = base inserted + updated + skipped still reconciles."""
        return max(len(rows) - accounted, 0) if spec.source.connector == "cdc" else 0

    def merge_base(self, spec: ObjectSpec, rows: list[dict[str, Any]], now: datetime) -> MergeResult:
        """SCD1 MERGE on the null-safe key: insert new keys, update changed rows, skip exact duplicates, remove
        a key whose last change is a delete. SCD2 keeps history instead (_write_base_scd2)."""
        incoming, skipped = self._base_incoming(spec, rows)
        got = self._write_base(spec, incoming, now)
        skipped += got.skipped
        skipped += self._superseded(spec, rows, got.inserted + got.updated + skipped)
        return MergeResult(inserted=got.inserted, updated=got.updated, skipped=skipped, deleted=got.deleted)

    def _write_base(self, spec: ObjectSpec, incoming: dict[str, dict[str, Any]], now: datetime) -> MergeResult:
        """Merge one row for each key into base."""
        if spec.base.history == "scd2":
            return self._write_base_scd2(spec, incoming, now)
        if spec.base.history != "scd1":
            raise NotImplementedError(f"base history {spec.base.history!r} is not supported by the local engine")
        rh, op = self.settings.col("record_hash"), self.settings.col("op_type")
        tbl, skipped = self.table(spec, "base"), 0

        existing: dict[str, dict[str, Any]] = {}
        if incoming:
            found = tbl.scan(row_filter=In("key_hash", list(incoming)),
                             selected_fields=("key_hash", rh, "created_ts")).to_arrow().to_pylist()
            existing = {e["key_hash"]: e for e in found}

        inserts, updates, removed = [], [], []
        for k, r in incoming.items():
            old = existing.get(k)
            if r.get(op) == OP_DELETE:
                if old is None:
                    skipped += 1
                else:
                    removed.append(k)
            elif old is None:
                inserts.append({**r, "created_ts": now, "updated_ts": now})
            elif old[rh] == r[rh] and spec.base.dedupe == "exact_duplicates":
                skipped += 1
            else:
                updates.append({**r, "created_ts": old["created_ts"], "updated_ts": now})

        if updates or inserts or removed:
            with tbl.transaction() as tx:
                if updates or removed:
                    tx.delete(In("key_hash", [u["key_hash"] for u in updates] + removed))
                if updates or inserts:
                    tx.append(self._arrow(spec, "base", inserts + updates))
        return MergeResult(inserted=len(inserts), updated=len(updates) + len(removed), skipped=skipped,
                           deleted=len(removed))

    def _write_base_scd2(self, spec: ObjectSpec, incoming: dict[str, dict[str, Any]], now: datetime) -> MergeResult:
        """SCD2 MERGE: one current version per key, older versions kept with their validity window.

        New key: insert a current version (record_effective_date = load time, record_expiration_date = the open
        end date, latest_row_indicator Y). Changed row (different record hash than the current version): close
        the current version (record_expiration_date = load time, latest_row_indicator N) and insert the new one.
        Same record hash as the current version: skipped, so reprocessing the same data adds nothing. Deleted key:
        close the current version (D214); when the key comes back it gets a new one. Rows written before the object
        switched to SCD2 have no indicator and count as current.
        """
        rh = self.settings.col("record_hash")
        tbl, skipped = self.table(spec, "base"), 0
        current: dict[str, dict[str, Any]] = {}
        if incoming:
            found = tbl.scan(row_filter=In("key_hash", list(incoming))).to_arrow().to_pylist()
            current = {e["key_hash"]: e for e in found if self.is_current(e)}

        inserts, closed, versions, gone = [], [], [], 0
        for k, r in incoming.items():
            old = current.get(k)
            if r.get(self.settings.col("op_type")) == OP_DELETE:
                if old is None:
                    skipped += 1
                else:
                    closed.append(self._ended(old, now))
                    gone += 1
                continue
            new = {**r, "created_ts": now, "updated_ts": now, **self._version(now, None, True)}
            if old is None:
                inserts.append(new)
            elif old[rh] == r[rh]:
                skipped += 1
            else:
                closed.append(self._ended(old, now))
                versions.append(new)

        if inserts or closed:
            with tbl.transaction() as tx:
                if closed:
                    tx.delete(And(In("key_hash", [c["key_hash"] for c in closed]), self._current_filter()))
                tx.append(self._arrow_kept(spec, "base", tbl, closed, versions + inserts))
        return MergeResult(inserted=len(inserts), updated=len(closed), skipped=skipped, deleted=gone)

    def rename_tables(self, old_table: str, new_table: str) -> list[str]:
        """Rename the staging, datalake and base tables of an object, and its change list. Data files stay where they
        are."""
        renamed = []
        with suppress(NoSuchTableError):
            self.catalog.rename_table(f"datalake.{change_list.table_name(old_table)}",
                                      f"datalake.{change_list.table_name(new_table)}")
        for layer in LAYERS:
            try:
                self.catalog.rename_table(f"{layer}.{old_table}", f"{layer}.{new_table}")
            except NoSuchTableError:
                continue
            renamed.append(layer)
        return renamed

    def read_table(self, spec: ObjectSpec, layer: str, limit: int | None = None) -> list[dict[str, Any]]:
        return self.table(spec, layer).scan(limit=limit).to_arrow().to_pylist()

    def count(self, spec: ObjectSpec, layer: str) -> int:
        tbl = self.table(spec, layer)
        return _cached_count(tbl, "all", lambda: tbl.scan(
            selected_fields=(self.settings.col("batch_id"),)).to_arrow().num_rows)

    def count_current(self, spec: ObjectSpec, layer: str = "datalake") -> int:
        """Current versions only (SCD2 latest rows); a table without the flag counts every row."""
        tbl = self.table(spec, layer)
        cur = self.settings.scd2("is_current")
        if cur not in {f.name for f in tbl.schema().fields}:
            return self.count(spec, layer)
        flag = self._flag["current"]

        def scan() -> int:
            values = tbl.scan(selected_fields=(cur,)).to_arrow().column(cur).to_pylist()
            return sum(1 for v in values if v is None or v == flag)

        return _cached_count(tbl, f"current:{cur}={flag}", scan)

    def duplicate_current_keys(self, spec: ObjectSpec, layer: str = "datalake") -> list[str]:
        """key_hash values with more than one current version (D109); a correct SCD2 apply leaves none."""
        tbl = self.table(spec, layer)
        found = tbl.scan(row_filter=self._current_filter(), selected_fields=("key_hash",)).to_arrow()
        counts: dict[str, int] = defaultdict(int)
        for k in found.column("key_hash").to_pylist():
            counts[k] += 1
        return sorted(k for k, n in counts.items() if n > 1)

    # What a model reads to build only the changed rows (D192) --------------------------------------
    def _found(self, layer: str, name: str):
        ident = f"{layer}.{name}"
        try:
            return self.catalog.load_table(ident)
        except NoSuchTableError:
            pass
        with suppress(NoSuchTableError):  # a run stopped in replace_table, after the old table was gone
            if self.catalog.load_table(f"{ident}__new").properties.get(REPLACES) == ident:
                self.catalog.rename_table(f"{ident}__new", ident)
                return self.catalog.load_table(ident)
        return None

    @staticmethod
    def _saves(tbl, snapshot_id: int | None = None) -> Iterator[Any]:
        """The saves behind a snapshot (the current one by default), newest first."""
        snap = tbl.current_snapshot() if snapshot_id is None else tbl.snapshot_by_id(snapshot_id)
        while snap is not None:
            yield snap
            snap = tbl.snapshot_by_id(snap.parent_snapshot_id) if snap.parent_snapshot_id is not None else None

    def save_place(self, layer: str, name: str) -> dict[str, Any] | None:
        """The table's latest save that changed rows, and the place in its change list that belongs to it. None for a
        table without rows: a model then reads other rows (D128)."""
        tbl = self._found(layer, name)
        for snap in self._saves(tbl) if tbl is not None else ():
            if snap.summary is None or snap.summary.operation != Operation.REPLACE:
                if snap.summary is not None and snap.summary.additional_properties.get("total-records") == "0":
                    return None
                at = snap.summary.additional_properties.get(change_list.POSITION) if snap.summary else None
                return {"snapshot": snap.snapshot_id, "list": int(at) if at else None}
        return None

    def has_save(self, layer: str, name: str, snapshot_id: int) -> bool:
        tbl = self._found(layer, name)
        return tbl is not None and any(s.snapshot_id == snapshot_id for s in self._saves(tbl))

    def listed_keys(self, layer: str, name: str, after: int, upto: int) -> tuple[bool, pa.Table | None]:
        """The keys a change list got after one of its saves, up to another: whether a row says that all rows may have
        changed, and the keys. No keys when the list does not have both saves in this order."""
        tbl = self._found(layer, name)
        if tbl is None or after == upto or after not in [s.snapshot_id for s in self._saves(tbl, upto)]:
            return False, None
        old = {t.file.file_path for t in tbl.scan(snapshot_id=after).plan_files()}
        scan = tbl.scan(snapshot_id=upto, selected_fields=("key_hash", "change_type"))
        reader = ArrowScan(tbl.metadata, tbl.io, scan.projection(), scan.row_filter)
        rows = reader.to_table([t for t in scan.plan_files() if t.file.file_path not in old])
        everything = change_list.ALL in rows["change_type"].unique().to_pylist()
        keys = pc.unique(rows["key_hash"]).drop_null()
        return everything, pa.table({"key_hash": keys})

    def model_place(self, layer: str, name: str) -> str | None:
        """What the model's last run saved with its rows (change_list.READ_UP_TO)."""
        tbl = self._found(layer, name)
        return (self._last_save(tbl) or {}).get(change_list.READ_UP_TO) if tbl is not None else None

    def table_columns(self, layer: str, name: str) -> list[str] | None:
        tbl = self._found(layer, name)
        return tbl.schema().column_names if tbl is not None else None

    # Model tables (D51) -------------------------------------------------------------------------
    def load_arrow(self, layer: str, name: str, save: int | None = None, versions: bool = False) -> pa.Table | None:
        """The whole table as Arrow, now or as of one of its saves; None when it does not exist yet (never creates it).
        Of a model that keeps history only the latest rows, unless `versions` asks for all (D214)."""
        tbl = self._found(layer, name)
        if tbl is None:
            return None
        data = standard_columns.arrange(self.settings, layer, tbl.scan(snapshot_id=save).to_arrow())
        if layer == "datalake" and self.as_of is not None:
            return model_history.lake_at(self.settings, data, self.as_of)
        if not model_history.keeps(tbl.properties):
            return data
        return model_history.every_version(self.settings, data) if versions else \
            model_history.latest(self.settings, data, tbl.properties)

    def stored(self, layer: str, name: str) -> Any:
        """The Iceberg table, or None when it does not exist."""
        return self._found(layer, name)

    def table_says(self, layer: str, name: str, what: str = model_history.PROPERTY) -> str | None:
        """A property of model_history that a model's table has: the print of the logic behind its latest versions, or another
        one. None when it does not have it."""
        tbl = self._found(layer, name)
        return tbl.properties.get(what) if tbl is not None else None

    def count_versions(self, layer: str, name: str) -> tuple[int, int | None] | None:
        tbl = self._found(layer, name)
        return model_history.count(self.settings, tbl) if tbl is not None else None

    def bring_rows(self, layer: str, name: str, other: str, before: datetime | None = None, by: str = "", number: Any = None) -> None:
        """The rows of another table without old versions, whose keys this table does not have. With `before` only the ones whose
        time in the column `by` is earlier. `number` gives them their version numbers again (D217)."""
        rows, tbl = self.load_arrow(layer, other, versions=True), self._found(layer, name)
        if rows is None or "key_hash" not in rows.column_names:
            return
        start = by if by in rows.column_names else "updated_ts"
        if before is not None:
            rows = rows.filter(pc.less(rows[start], pa.scalar(before, pa.timestamp("us", tz="UTC"))))
        if tbl is None:
            says = {k: v for k, v in self._found(layer, other).properties.items() if k in model_history.SAYS}
            return self.replace_table(layer, name, rows, says=says) if rows.num_rows else None
        there = tbl.scan().to_arrow()
        rows = rows.filter(pc.invert(pc.is_in(rows["key_hash"], there["key_hash"].combine_chunks())))
        if rows.num_rows:
            rows = model_history.fit(number(model_history.as_versions(self.settings, rows)), there.schema)
            self.replace_table(layer, name, pa.concat_tables([there, rows]))

    def take_place_of(self, layer: str, name: str, other: str, wanted: int = table_format.DEFAULT) -> None:
        """The table gets all rows of another one that keeps history, and what it says about them, in one save (D217). The time
        when a key was first written stays."""
        tbl, old = self._found(layer, other), self.load_arrow(layer, name, versions=True)
        rows = tbl.scan().to_arrow()
        if old is not None and {"key_hash", "created_ts"} <= set(old.column_names):
            first = dict(zip(old["key_hash"].to_pylist(), old["created_ts"].to_pylist()))
            made = [min(c, first.get(k) or c) for k, c in zip(rows["key_hash"].to_pylist(), rows["created_ts"].to_pylist())]
            n = rows.column_names.index("created_ts")
            rows = rows.set_column(n, rows.schema.field(n), pa.array(made, rows.schema.field(n).type))
        self.replace_table(layer, name, rows, says={k: tbl.properties.get(k, "") for k in model_history.SAYS})

    def drop_table(self, layer: str, name: str) -> None:
        """The table and its files."""
        for n in (name, f"{name}__new"):
            with suppress(NoSuchTableError):
                self.catalog.drop_table(f"{layer}.{n}")
        shutil.rmtree(self.settings.warehouse / layer / name, ignore_errors=True)

    def versions_of(self, layer: str, name: str, key_hash: str) -> pa.Table | None:
        tbl = self._found(layer, name)
        return model_history.versions_of(self.settings, tbl, key_hash) if tbl is not None else None

    def replace_table(self, layer: str, name: str, data: pa.Table, place: str | None = None,
                      load: change_list.Load | None = None, changes: Iterable[dict[str, Any]] = (),
                      says: dict[str, str] | None = None) -> None:
        """Rebuild a model's output in full. A changed schema recreates the table (models are rebuilt, not merged).
        A model that builds only its changed rows gives the `place` its save carries (D192), and the run and its
        `changes` for its change list. `says`: what the table says about its versions and its keys (D214, D216)."""
        try:
            self.catalog.create_namespace(layer)
        except NamespaceAlreadyExistsError:
            pass
        carry = {}
        if place and load:
            carry = {change_list.READ_UP_TO: place,
                     **self._list_model_changes(layer, name, data.schema.names, load, list(changes))}
        ident, tbl = f"{layer}.{name}", self._found(layer, name)
        if tbl is not None and [f.name for f in tbl.schema().fields] == data.schema.names:
            try:
                if not says or says.items() <= tbl.properties.items():
                    tbl.overwrite(data, snapshot_properties=carry)
                else:
                    with tbl.transaction() as tx:
                        tx.set_properties(says)
                        tx.overwrite(data, snapshot_properties=carry)
                return
            except (ValueError, TypeError):  # a column changed type
                pass
        # The new table is complete before the old one goes: it can have old versions that nothing can build again
        made = f"{ident}__new" if tbl is not None else ident
        if tbl is not None:
            with suppress(NoSuchTableError):
                self.catalog.drop_table(made)
        self.catalog.create_table(made, schema=data.schema, location=tbl.location() if tbl is not None else None,
                                  properties=TABLE_PROPERTIES | {REPLACES: ident} | (says or {})).overwrite(data, snapshot_properties=carry)
        if tbl is not None:
            self.catalog.drop_table(ident)
            self.catalog.rename_table(made, ident)
