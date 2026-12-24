"""Database drivers behind the jdbc connector: a small registry keyed by URL scheme (D49).

The jdbc connector speaks Python DB-API, so a driver is only "open a connection, list tables, describe
a table, quote a name". SQLite ships with Python and backs the local sample database. ODBC (pyodbc) is
wired in but optional: install it and a vendor ODBC driver to read SQL Server, Postgres, Oracle and so on.
Another organisation can register its own driver (for example a JDBC bridge) with register_driver().

Connection URLs, never stored in specs (specs hold the env var name in connection_ref):

    sqlite:///relative/to/repo.db       sqlite:////absolute/path.db      sqlite:///C:/path/on/windows.db
    jdbc:sqlite:relative/path.db        odbc:DSN=finance;UID=reader      odbc:Driver={...};Server=...

A leading "jdbc:" is accepted and ignored, so JDBC-style URLs copied from another tool work for SQLite.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


class DbConnectionError(ValueError):
    """The URL is malformed, the driver is missing, or the database cannot be opened."""


@dataclass
class TableInfo:
    schema: str
    table: str
    kind: str = "table"  # table or view


@dataclass
class ColumnInfo:
    name: str
    db_type: str
    nullable: bool = True
    pk_position: int | None = None  # 1-based position in the primary key


class Driver(Protocol):
    name: str
    label: str

    def connect(self, target: str, root: Path) -> Any: ...
    def list_tables(self, conn: Any) -> list[TableInfo]: ...
    def describe(self, conn: Any, schema: str, table: str) -> list[ColumnInfo]: ...
    def quote(self, name: str) -> str: ...
    def placeholder(self) -> str: ...
    def describe_target(self, target: str) -> str: ...


def _ansi_quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def limit_sql(style: str | None, columns: str, source: str, n: int) -> str:
    """SELECT the first n rows in the database's own syntax, so a preview never makes the server send the whole
    table (D69). style: limit (SQLite, PostgreSQL, MySQL), top (SQL Server, Teradata), fetch_first (Oracle 12c+);
    None for an unknown ODBC database, where the caller stops fetching after n rows instead."""
    n = max(1, int(n))
    if style == "limit":
        return f"SELECT {columns} FROM {source} LIMIT {n}"
    if style == "top":
        return f"SELECT TOP {n} {columns} FROM {source}"
    if style == "fetch_first":
        return f"SELECT {columns} FROM {source} FETCH FIRST {n} ROWS ONLY"
    return f"SELECT {columns} FROM {source}"


def stream_cursor(driver: Any, conn: Any) -> Any:
    """A cursor that streams rows from the server in batches, when the driver has one (D69). Default DB-API
    cursors of some drivers (psycopg, pymysql) buffer the whole result in memory on execute."""
    make = getattr(driver, "stream_cursor", None)
    return make(conn) if make else conn.cursor()


def exact_cursor(driver: Any, conn: Any) -> Any:
    """A cursor that returns decimals as decimals, for a driver that would make them floating point numbers (D203)."""
    make = getattr(driver, "exact_cursor", None)
    return make(conn) if make else conn.cursor()


class SqliteDriver:
    """SQLite from the standard library. SQLite has no schemas, so sibling files named <stem>.<schema>.db
    are attached as schemas: finance.db + finance.gl.db reads like a server with a gl schema."""

    name = "sqlite"
    label = "SQLite (built in)"
    limit_style = "limit"

    def path(self, target: str, root: Path) -> Path:
        rest = target
        if rest.startswith("//"):
            rest = rest[2:]
            if rest.startswith("/"):
                rest = rest[1:]  # sqlite:///x -> x (relative); sqlite:////x -> /x (absolute)
        if not rest:
            raise DbConnectionError("the sqlite URL has no file path, for example sqlite:///data/finance.db")
        p = Path(rest)
        return p if p.is_absolute() else (root / p)

    def connect(self, target: str, root: Path) -> sqlite3.Connection:
        path = self.path(target, root)
        if not path.exists():
            raise DbConnectionError(f"database file not found: {path.name} (looked in {path.parent})")
        try:
            conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, check_same_thread=False)
            for sibling in sorted(path.parent.glob(f"{path.stem}.*{path.suffix}")):
                schema = sibling.name[len(path.stem) + 1 : -len(path.suffix) or None]
                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", schema) and schema not in ("main", "temp"):
                    conn.execute("ATTACH DATABASE ? AS " + _ansi_quote(schema), (f"file:{sibling.as_posix()}?mode=ro",))
            conn.execute("SELECT 1").fetchone()
        except sqlite3.Error as exc:
            raise DbConnectionError(f"cannot open {path.name}: {exc}") from exc
        return conn

    def list_tables(self, conn: sqlite3.Connection) -> list[TableInfo]:
        out: list[TableInfo] = []
        for _, schema, _ in conn.execute("PRAGMA database_list").fetchall():
            if schema == "temp":
                continue
            rows = conn.execute(
                f"SELECT name, type FROM {_ansi_quote(schema)}.sqlite_master "
                "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
            out += [TableInfo(schema, name, kind) for name, kind in rows]
        return out

    def describe(self, conn: sqlite3.Connection, schema: str, table: str) -> list[ColumnInfo]:
        rows = conn.execute(f"PRAGMA {_ansi_quote(schema)}.table_info({_ansi_quote(table)})").fetchall()
        if not rows:
            raise DbConnectionError(f"table {schema}.{table} not found")
        return [ColumnInfo(name=r[1], db_type=r[2] or "", nullable=not r[3] and not r[5], pk_position=r[5] or None)
                for r in rows]

    def quote(self, name: str) -> str:
        return _ansi_quote(name)

    def placeholder(self) -> str:
        return "?"

    def describe_target(self, target: str) -> str:
        return f"file {Path(self.path(target, Path('.'))).name}"


class OdbcDriver:
    """Any database with an ODBC driver, through pyodbc (pip install pyodbc; no admin rights needed for
    pyodbc itself, but the vendor ODBC driver must be installed). Uses ODBC catalog calls, so it does not
    depend on one vendor's system tables."""

    name = "odbc"
    label = "ODBC (pyodbc)"
    limit_style: str | None = None  # unknown database behind the DSN: fetch n rows and stop

    def _module(self):
        try:
            import pyodbc  # type: ignore[import-not-found]
        except ImportError as exc:
            raise DbConnectionError("the odbc driver needs pyodbc: run  python -m pip install pyodbc") from exc
        return pyodbc

    def connect(self, target: str, root: Path) -> Any:
        pyodbc = self._module()
        try:
            return pyodbc.connect(target, readonly=True, timeout=15)
        except pyodbc.Error as exc:
            raise DbConnectionError(f"ODBC connection failed: {exc}") from exc

    def list_tables(self, conn: Any) -> list[TableInfo]:
        skip = {"INFORMATION_SCHEMA", "sys", "pg_catalog", "information_schema"}
        rows = conn.cursor().tables(tableType="TABLE,VIEW").fetchall()
        return [TableInfo(r.table_schem or "", r.table_name, "view" if r.table_type == "VIEW" else "table")
                for r in rows if (r.table_schem or "") not in skip]

    def describe(self, conn: Any, schema: str, table: str) -> list[ColumnInfo]:
        cur = conn.cursor()
        cols = cur.columns(table=table, schema=schema or None).fetchall()
        if not cols:
            raise DbConnectionError(f"table {schema}.{table} not found")
        pk = {r.column_name: r.key_seq for r in cur.primaryKeys(table, schema=schema or None).fetchall()}
        out = []
        for c in cols:
            db_type = c.type_name
            if c.decimal_digits is not None and db_type.lower() in ("decimal", "numeric"):
                db_type = f"{db_type}({c.column_size},{c.decimal_digits})"
            out.append(ColumnInfo(c.column_name, db_type, bool(c.nullable), pk.get(c.column_name)))
        return out

    def quote(self, name: str) -> str:
        return _ansi_quote(name)

    def placeholder(self) -> str:
        return "?"

    def describe_target(self, target: str) -> str:
        m = re.search(r"(?:DSN|Server)=([^;]+)", target, re.I)
        return f"ODBC {m.group(0)}" if m else "ODBC connection"


DRIVERS: dict[str, Driver] = {"sqlite": SqliteDriver(), "odbc": OdbcDriver()}


def register_driver(scheme: str, driver: Driver) -> None:
    """Plug in another driver, for example a JDBC bridge, under its URL scheme."""
    DRIVERS[scheme.lower()] = driver


def split_url(url: str) -> tuple[Driver, str]:
    """(driver, target) for a connection URL; the target is everything after '<scheme>:'."""
    text = (url or "").strip()
    if text.lower().startswith("jdbc:"):
        text = text[5:]
    scheme, sep, target = text.partition(":")
    if not sep or not scheme:
        raise DbConnectionError("a connection URL starts with a driver, for example sqlite:///data/finance.db")
    driver = DRIVERS.get(scheme.lower())
    if driver is None:
        raise DbConnectionError(f"no driver for {scheme!r}; available: {', '.join(sorted(DRIVERS))}")
    return driver, target


def safe_label(url: str) -> str:
    """A description of the URL with no secrets, safe to show in the UI and logs."""
    try:
        driver, target = split_url(url)
    except DbConnectionError:
        return "unrecognised URL"
    return f"{driver.name}: {driver.describe_target(target)}"
