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
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Iterator

from prism.connectors.jdbc.drivers import (ColumnInfo, DbConnectionError, Driver, TableInfo, exact_cursor, limit_sql,
                                          split_url, stream_cursor)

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

    def row_count(self, schema: str, table: str) -> int | None:
        """Rows in the table, or None when counting fails (a view the account may not count, a timeout)."""
        try:
            cur = self.conn.cursor()
            cur.execute(f"SELECT COUNT(*) FROM {self.qualified(schema, table)}")
            return int(cur.fetchone()[0])
        except Exception:  # noqa: BLE001 - the count is informational; import goes on without it
            return None

    def numbers(self, schema: str, table: str, totals: dict[str, int], *,
                by: str | None = None, upto: tuple[str, Any] | None = None, limit: int = 1) -> list[tuple]:
        """The rows of `numbers_sql`. `upto` (column, value) leaves out the rows after that value. At most `limit` rows
        are read (D204)."""
        q = self.driver.quote
        sql = numbers_sql(q, self.qualified(schema, table), totals, by)
        where, params = self._where(None, upto)
        cur = exact_cursor(self.driver, self.conn)
        cur.execute(sql + where + (f" GROUP BY {q(by)}" if by else ""), *([params] if params else []))
        rows = [tuple(r) for r in cur.fetchmany(limit if by else 1)]
        try:
            cur.close()
        except Exception:  # noqa: BLE001 - as in sample: the rows are read already
            pass
        return rows

    def keys(self, schema: str, table: str, columns: list[str], *, after: tuple[str, Any] | None = None,
             upto: tuple[str, Any] | None = None) -> Iterator[tuple]:
        """The key columns of every row, or of the rows after or up to a value of one column, read in batches."""
        cols = ", ".join(self.driver.quote(c) for c in columns)
        where, params = self._where(after, upto)
        cur = stream_cursor(self.driver, self.conn)
        try:
            cur.execute(f"SELECT {cols} FROM {self.qualified(schema, table)}{where}", *([params] if params else []))
            while batch := cur.fetchmany(FETCH_BATCH):
                yield from (tuple(r) for r in batch)
        finally:
            try:
                cur.close()
            except Exception:  # noqa: BLE001
                pass

    def _where(self, after: tuple[str, Any] | None, upto: tuple[str, Any] | None) -> tuple[str, tuple]:
        """After a value, as an incremental extract reads; or the rest, with the rows where the column is blank."""
        q, mark = self.driver.quote, self.driver.placeholder()
        if after:
            return f" WHERE {q(after[0])} > {mark}", (after[1],)
        if upto:
            return f" WHERE ({q(upto[0])} <= {mark} OR {q(upto[0])} IS NULL)", (upto[1],)
        return "", ()

    def sample(self, schema: str, table: str, columns: list[str], limit: int) -> list[tuple]:
        """The first rows only: the database limits the query, so a preview of a big table stays small (D69)."""
        cols = ", ".join(self.driver.quote(c) for c in columns)
        cur = self.conn.cursor()
        cur.execute(limit_sql(getattr(self.driver, "limit_style", None), cols, self.qualified(schema, table), limit))
        rows = [tuple(r) for r in cur.fetchmany(limit)]
        try:
            cur.close()
        except Exception:  # noqa: BLE001 - some drivers drain the result on close; the rows are read already
            pass
        return rows


def numbers_sql(quote: Callable[[str], str], table: str, totals: dict[str, int], by: str | None) -> str:
    """One row for each value of `by` (or one row): the value, the row count and the total of each column, still without
    the GROUP BY. `totals` gives the decimals of each column: every value is made such a decimal before it is added,
    because floating point columns add up to 250.0000003 and whole numbers can overflow. Each column has a name, because
    a runtime reads the result by name (D209)."""
    values = [(quote(by) if by else "NULL", "group_value"), ("COUNT(*)", "row_count"),
              *((f"SUM(CAST({quote(c)} AS DECIMAL(38, {scale})))", f"total_{n}") for n, (c, scale) in enumerate(totals.items(), 1))]
    return f"SELECT {', '.join(f'{value} AS {quote(name)}' for value, name in values)} FROM {table}"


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
    path: Path | None  # first file; None when an incremental extract found no changed rows
    rows: int
    columns: list[str]
    watermark: Any = None  # highest watermark value in this extract, raw from the driver
    paths: list[Path] = field(default_factory=list)  # every part, in order (one unless the table was chunked)


def part_path(target: Path, n: int) -> Path:
    return target.with_name(f"{target.stem}_part{n:04d}{target.suffix}")


def extract_table(conn: Connection, schema: str, table: str, target: Path, *, key: list[str] | None = None,
                  watermark_column: str | None = None, since: Any = None, chunk_rows: int | None = None) -> Extract:
    """Write SELECT * (or the rows past the watermark) to CSV. Every table column is written, so the pipeline can
    compare the header with the spec and flag a schema change.

    Rows stream from the server in batches (a server-side cursor where the driver has one) and go straight to
    disk, so memory stays flat however big the table is. With chunk_rows, the extract is split into part files of
    at most chunk_rows rows each (target_part0001.csv, ...), each with the header, which the caller loads one by
    one (D69); a table that fits in one chunk is written to target as before."""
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
    cur = stream_cursor(conn.driver, conn.conn)
    cur.execute(sql, params) if params else cur.execute(sql)
    wm_index = columns.index(watermark_column) if watermark_column else None
    high = since
    rows = 0
    limit = chunk_rows if chunk_rows and chunk_rows > 0 else None
    target.parent.mkdir(parents=True, exist_ok=True)
    parts: list[Path] = []  # finished .part files, renamed at the end
    fh = writer = None
    in_part = 0

    def open_part() -> None:
        nonlocal fh, writer, in_part
        tmp = part_path(target, len(parts) + 1).with_suffix(target.suffix + ".part")
        fh = tmp.open("w", newline="", encoding="utf-8")
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(columns)
        parts.append(tmp)
        in_part = 0

    try:
        open_part()
        while True:
            batch = cur.fetchmany(FETCH_BATCH)
            if not batch:
                break
            for r in batch:
                if limit and in_part >= limit:
                    fh.close()
                    open_part()
                writer.writerow([to_text(v) for v in r])
                in_part += 1
                if wm_index is not None and r[wm_index] is not None and (high is None or r[wm_index] > high):
                    high = r[wm_index]
            rows += len(batch)
    except BaseException:
        if fh:
            fh.close()
        for p in parts:
            p.unlink(missing_ok=True)
        raise
    finally:
        try:
            cur.close()
        except Exception:  # noqa: BLE001
            pass
    fh.close()
    if rows == 0 and watermark_column and since is not None:
        for p in parts:
            p.unlink(missing_ok=True)
        return Extract(path=None, rows=0, columns=columns, watermark=since)
    if len(parts) == 1:
        parts[0].replace(target)
        return Extract(path=target, rows=rows, columns=columns, watermark=high, paths=[target])
    final = []
    for i, tmp in enumerate(parts, start=1):
        dest = part_path(target, i)
        tmp.replace(dest)
        final.append(dest)
    return Extract(path=final[0], rows=rows, columns=columns, watermark=high, paths=final)
