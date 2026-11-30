"""Local Iceberg engine: PyIceberg with a SQLite catalog and a local warehouse folder. No Java needed.

Tables: staging.<table>, datalake.<table> (append-only, partitioned by load date), base.<table> (SCD1 MERGE).
"""

from __future__ import annotations

import os
import warnings
from datetime import datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
from pyiceberg.catalog.sql import SqlCatalog
from pyiceberg.exceptions import NamespaceAlreadyExistsError, NoSuchTableError
from pyiceberg.expressions import EqualTo, In

from prism.core.config import Settings
from prism.core.spec import ObjectSpec
from prism.core.staging import key_hash
from prism.core.types import arrow_type
from prism.engine.base import MergeResult

LAYERS = ("staging", "datalake", "base")
TABLE_PROPERTIES = {
    "format-version": "2",
    # Merge-on-read per the platform standard. Spark honours these; PyIceberg writes copy-on-write.
    "write.delete.mode": "merge-on-read",
    "write.update.mode": "merge-on-read",
    "write.merge.mode": "merge-on-read",
}
UTC_TS = pa.timestamp("us", tz="UTC")

# PyIceberg warns that it falls back to copy-on-write and when an overwrite deletes nothing; both are expected here.
warnings.filterwarnings("ignore", message="Merge on read is not yet supported", category=UserWarning)
warnings.filterwarnings("ignore", message="Delete operation did not match any records", category=UserWarning)


def warehouse_location(path: Path) -> str:
    """Windows: a plain drive path (C:/...), which PyIceberg 0.12+ treats as local. Elsewhere: a file:// URI."""
    if os.name == "nt":
        return path.resolve().as_posix()
    return path.resolve().as_uri()


class LocalIcebergEngine:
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
        for ns in LAYERS:
            try:
                self.catalog.create_namespace(ns)
            except NamespaceAlreadyExistsError:
                pass

    def close(self) -> None:
        """Release the catalog's database connections (Windows keeps open files locked)."""
        self.catalog.engine.dispose()

    # Schemas ---------------------------------------------------------------------------------
    def _business_fields(self, spec: ObjectSpec) -> list[pa.Field]:
        return [pa.field(c.name, arrow_type(c.type)) for c in spec.columns]

    def _landing_fields(self) -> list[pa.Field]:
        c = self.settings.col
        return [
            pa.field(c("batch_id"), pa.string()),
            pa.field(c("load_timestamp"), UTC_TS),
            pa.field(c("record_hash"), pa.string()),
            pa.field(c("op_type"), pa.string()),
            pa.field(c("schema_version"), pa.int32()),
            pa.field(c("source_file"), pa.string()),
        ]

    def schema(self, spec: ObjectSpec, layer: str) -> pa.Schema:
        if layer == "staging":
            return pa.schema(self._business_fields(spec) + self._landing_fields())
        if layer == "datalake":
            return pa.schema(self._business_fields(spec) + self._landing_fields() + [pa.field("load_date", pa.date32())])
        c = self.settings.col
        return pa.schema(
            [pa.field("key_hash", pa.string())]
            + self._business_fields(spec)
            + [
                pa.field(c("batch_id"), pa.string()),
                pa.field(c("record_hash"), pa.string()),
                pa.field(c("source_file"), pa.string()),
                pa.field("created_ts", UTC_TS),
                pa.field("updated_ts", UTC_TS),
            ]
        )

    def table(self, spec: ObjectSpec, layer: str):
        ident = f"{layer}.{spec.table_name}"
        try:
            tbl = self.catalog.load_table(ident)
        except NoSuchTableError:
            tbl = None
        if tbl is not None:
            # A newer spec version may add columns: evolve the table (new columns are null for old rows).
            wanted = self.schema(spec, layer)
            have = {f.name for f in tbl.schema().fields}
            if any(f.name not in have for f in wanted):
                with tbl.update_schema() as update:
                    update.union_by_name(wanted)
                tbl = self.catalog.load_table(ident)
            return tbl
        else:
            tbl = self.catalog.create_table(ident, schema=self.schema(spec, layer), properties=TABLE_PROPERTIES)
            if layer == "datalake":
                with tbl.update_spec() as update:
                    update.add_identity("load_date")
            return tbl

    def _arrow(self, spec: ObjectSpec, layer: str, rows: list[dict[str, Any]]) -> pa.Table:
        schema = self.schema(spec, layer)
        return pa.Table.from_pylist([{f.name: r.get(f.name) for f in schema} for r in rows], schema=schema)

    # Layers ----------------------------------------------------------------------------------
    def write_staging(self, spec: ObjectSpec, rows: list[dict[str, Any]]) -> int:
        """Staging holds the current batch only."""
        tbl = self.table(spec, "staging")
        tbl.overwrite(self._arrow(spec, "staging", rows))
        return len(rows)

    def append_datalake(self, spec: ObjectSpec, rows: list[dict[str, Any]]) -> None:
        tbl = self.table(spec, "datalake")
        ts_col = self.settings.col("load_timestamp")
        enriched = [{**r, "load_date": r[ts_col].date()} for r in rows]
        tbl.append(self._arrow(spec, "datalake", enriched))

    def count_datalake_batch(self, spec: ObjectSpec, batch_id: str) -> int:
        tbl = self.table(spec, "datalake")
        return tbl.scan(row_filter=EqualTo(self.settings.col("batch_id"), batch_id),
                        selected_fields=(self.settings.col("batch_id"),)).to_arrow().num_rows

    def merge_base(self, spec: ObjectSpec, rows: list[dict[str, Any]], now: datetime) -> MergeResult:
        """SCD1 MERGE on the null-safe key: insert new keys, update changed rows, skip exact duplicates."""
        if spec.base.history != "scd1":
            raise NotImplementedError("scd2 is not implemented in the local engine yet")
        rh = self.settings.col("record_hash")
        tbl = self.table(spec, "base")

        incoming: dict[str, dict[str, Any]] = {}
        skipped = 0
        for r in rows:
            k = key_hash(spec, r)
            if k in incoming and incoming[k][rh] == r[rh] and spec.base.dedupe == "exact_duplicates":
                skipped += 1  # exact duplicate inside the same file
                continue
            incoming[k] = {**r, "key_hash": k}

        existing: dict[str, dict[str, Any]] = {}
        if incoming:
            found = tbl.scan(row_filter=In("key_hash", list(incoming)),
                             selected_fields=("key_hash", rh, "created_ts")).to_arrow().to_pylist()
            existing = {e["key_hash"]: e for e in found}

        inserts, updates = [], []
        for k, r in incoming.items():
            old = existing.get(k)
            if old is None:
                inserts.append({**r, "created_ts": now, "updated_ts": now})
            elif old[rh] == r[rh] and spec.base.dedupe == "exact_duplicates":
                skipped += 1
            else:
                updates.append({**r, "created_ts": old["created_ts"], "updated_ts": now})

        if updates or inserts:
            with tbl.transaction() as tx:
                if updates:
                    tx.delete(In("key_hash", [u["key_hash"] for u in updates]))
                tx.append(self._arrow(spec, "base", inserts + updates))
        return MergeResult(inserted=len(inserts), updated=len(updates), skipped=skipped)

    def rename_tables(self, old_table: str, new_table: str) -> list[str]:
        """Rename the staging, datalake and base tables of an object. Data files stay where they are."""
        renamed = []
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
        return self.table(spec, layer).scan(selected_fields=(self.settings.col("batch_id"),)).to_arrow().num_rows

    # Model tables (D51) -------------------------------------------------------------------------
    def load_arrow(self, layer: str, name: str) -> pa.Table | None:
        """The whole table as Arrow, or None when it does not exist yet (never creates it)."""
        try:
            return self.catalog.load_table(f"{layer}.{name}").scan().to_arrow()
        except NoSuchTableError:
            return None

    def replace_table(self, layer: str, name: str, data: pa.Table) -> None:
        """Rebuild a model's output in full. A changed schema recreates the table (models are rebuilt, not merged)."""
        try:
            self.catalog.create_namespace(layer)
        except NamespaceAlreadyExistsError:
            pass
        ident = f"{layer}.{name}"
        try:
            tbl = self.catalog.load_table(ident)
            if [f.name for f in tbl.schema().fields] != data.schema.names:
                self.catalog.drop_table(ident)
                tbl = None
        except NoSuchTableError:
            tbl = None
        if tbl is not None:
            try:
                tbl.overwrite(data)
                return
            except (ValueError, TypeError):  # a column changed type: recreate
                self.catalog.drop_table(ident)
        tbl = self.catalog.create_table(ident, schema=data.schema, properties=TABLE_PROPERTIES)
        tbl.overwrite(data)
