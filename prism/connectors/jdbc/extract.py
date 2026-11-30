"""jdbc connector: open a database, list and describe tables, extract a table to a landing CSV (D49).

An extract is written to landing as a CSV snapshot with the table's real column names as the header,
then runs through the same pipeline as a delivered file: landing checks, schema-change check against
the spec, staging tests, datalake append and base MERGE. A column added in the database therefore
stops the load and is flagged, exactly like a new column in a file.
"""

from __future__ import annotations

import csv
import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator

from prism.connectors.jdbc.drivers import ColumnInfo, DbConnectionError, Driver, TableInfo, split_url

FETCH_BATCH = 5000


@dataclass
class Connection:
    driver: Driver
    conn: Any

    def tables(self) -> list[TableInfo]:
        return self.driver.list_tables(self.conn)

    def describe(self, schema: str, table: str) -> list[ColumnInfo]:
        return self.driver.describe(self.conn, schema, table)

    def qualified(self, schema: str, table: str) -> str:
        q = self.driver.quote
        return f"{q(schema)}.{q(table)}" if schema else q(table)

    def row_count(self, schema: str, table: str) -> int:
        cur = self.conn.cursor()
        cur.execute(f"SELECT COUNT(*) FROM {self.qualified(schema, table)}")
        return int(cur.fetchone()[0])

    def sample(self, schema: str, table: str, columns: list[str], limit: int) -> list[tuple]:
        cols = ", ".join(self.driver.quote(c) for c in columns)
        cur = self.conn.cursor()
        cur.execute(f"SELECT {cols} FROM {self.qualified(schema, table)}")
        return [tuple(r) for r in cur.fetchmany(limit)]


@contextmanager
def connect(url: str, root: Path) -> Iterator[Connection]:
    driver, target = split_url(url)
    conn = driver.connect(target, root)
    try:
        yield Connection(driver, conn)
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001 - closing must not hide the real error
            pass


# Types ------------------------------------------------------------------------------------------------

_DECIMAL = re.compile(r"^(?:decimal|numeric|number|dec|money)\s*\(\s*(\d+)\s*(?:,\s*(\d+))?\s*\)")


def spec_type(db_type: str) -> str | None:
    """Spec type for a declared database type, or None when the declaration says nothing (SQLite)."""
    t = (db_type or "").strip().lower()
    if not t:
        return None
    m = _DECIMAL.match(t)
    if m:
        precision, scale = int(m.group(1)), int(m.group(2) or 0)
        precision = max(1, min(precision, 38))
        if scale == 0 and t.startswith("number") and precision <= 18:
            return "bigint"
        return f"decimal({precision},{min(scale, precision)})"
    if t in ("decimal", "numeric", "money", "smallmoney", "number"):
        return "decimal(18,2)" if "money" in t else "decimal(38,10)"
    if t.startswith(("bool", "bit")):
        return "boolean"
    if t.startswith(("bigint", "int8", "long", "integer", "bigserial")):  # SQLite INTEGER is 64-bit
        return "bigint"
    if t.startswith(("int", "smallint", "tinyint", "mediumint", "serial")):
        return "int"
    if t.startswith("datetimeoffset") or t.startswith(("timestamp", "datetime", "smalldatetime")):
        return "timestamp"
    if t == "date":
        return "date"
    if t.startswith(("real", "float", "double")):
        return "decimal(38,10)"
    return "string"  # char, varchar, text, clob, uuid, json, time and anything unknown


def to_text(value: Any) -> str:
    """One database value as the text a landing CSV holds; the spec types it again at staging."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(value) if value == value else ""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value.isoformat(sep=" ", timespec="seconds" if not value.microsecond else "microseconds")
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    return str(value)


# Extract ----------------------------------------------------------------------------------------------

@dataclass
class Extract:
    path: Path | None  # None when an incremental extract found no changed rows
    rows: int
    columns: list[str]
    watermark: Any = None  # highest watermark value in this extract, raw from the driver


def extract_table(conn: Connection, schema: str, table: str, target: Path, *, key: list[str] | None = None,
                  watermark_column: str | None = None, since: Any = None) -> Extract:
    """Write SELECT * (or the rows past the watermark) to a CSV at target. Every table column is written,
    so the pipeline can compare the header with the spec and flag a schema change."""
    columns = [c.name for c in conn.describe(schema, table)]
    if watermark_column and watermark_column not in columns:
        raise DbConnectionError(f"watermark column {watermark_column!r} is not in {schema}.{table}")
    q = conn.driver.quote
    sql = f"SELECT {', '.join(q(c) for c in columns)} FROM {conn.qualified(schema, table)}"
    params: tuple = ()
    if watermark_column and since is not None:
        sql += f" WHERE {q(watermark_column)} > {conn.driver.placeholder()}"
        params = (since,)
    order = [k for k in (key or []) if k in columns]
    if order:
        sql += " ORDER BY " + ", ".join(q(k) for k in order)
    cur = conn.conn.cursor()
    cur.execute(sql, params)
    wm_index = columns.index(watermark_column) if watermark_column else None
    high = since
    rows = 0
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".part")
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(columns)
        while True:
            batch = cur.fetchmany(FETCH_BATCH)
            if not batch:
                break
            for r in batch:
                writer.writerow([to_text(v) for v in r])
                if wm_index is not None and r[wm_index] is not None and (high is None or r[wm_index] > high):
                    high = r[wm_index]
            rows += len(batch)
    if rows == 0 and watermark_column and since is not None:
        tmp.unlink()
        return Extract(path=None, rows=0, columns=columns, watermark=since)
    tmp.replace(target)
    return Extract(path=target, rows=rows, columns=columns, watermark=high)
