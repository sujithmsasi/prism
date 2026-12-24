"""Database types for the jdbc connector: SQL Server, Oracle, PostgreSQL, MySQL, Teradata, SQLite (D55).

Each type says which Python library it needs, which sign-in methods it supports and which fields the
UI asks for. A connection is kept as one URL in .env (never in a spec), built from the form fields:

    sqlserver://user:password@host:1433/database?auth=sql&encrypt=yes
    sqlserver://host:1433/database?auth=windows                     (integrated, no password stored)
    oracle://user:password@host:1521/SERVICE_NAME?auth=password
    postgresql://user:password@host:5432/database?auth=password
    mysql://user:password@host:3306/database?auth=password
    teradata://user:password@host/database?auth=ldap
    sqlite:///relative/path.db

Every library here installs with pip, without admin rights. SQL Server additionally needs Microsoft's
ODBC driver, which is usually already on a company laptop. Oracle uses python-oracledb in thin mode, so
no Oracle client is needed.

Drivers are written against each vendor's catalog views. Only SQLite is exercised in the test suite;
the others are checked with fake DB-API modules for connection arguments, not against live servers.
"""

from __future__ import annotations

import importlib.util
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

from prism.connectors.jdbc.drivers import (DRIVERS, ColumnInfo, DbConnectionError, OdbcDriver, TableInfo,
                                           _ansi_quote)


@dataclass(frozen=True)
class AuthMethod:
    name: str
    label: str
    needs_user: bool = True
    needs_password: bool = True
    hint: str = ""


@dataclass(frozen=True)
class Option:
    name: str
    label: str
    default: str = ""
    choices: tuple[str, ...] = ()
    hint: str = ""


@dataclass(frozen=True)
class DbType:
    name: str
    label: str
    module: str              # import name, to check it is installed
    package: str             # pip install name
    default_port: int | None
    database_label: str
    auth: tuple[AuthMethod, ...]
    options: tuple[Option, ...] = ()
    note: str = ""
    file_based: bool = False

    def view(self) -> dict[str, Any]:
        return {
            "name": self.name, "label": self.label, "package": self.package,
            "install": f"python -m pip install {self.package}" if self.package else None,
            "installed": self.package == "" or importlib.util.find_spec(self.module) is not None,
            "default_port": self.default_port, "database_label": self.database_label, "note": self.note,
            "file_based": self.file_based,
            "auth": [a.__dict__ for a in self.auth],
            "options": [{**o.__dict__, "choices": list(o.choices)} for o in self.options],
        }


PASSWORD = AuthMethod("password", "User name and password")
DB_TYPES: dict[str, DbType] = {t.name: t for t in (
    DbType("sqlserver", "Microsoft SQL Server", "pyodbc", "pyodbc", 1433, "Database", (
        AuthMethod("sql", "SQL Server login (user and password)"),
        AuthMethod("windows", "Windows authentication (integrated)", False, False,
                   "Signs in as the Windows user running PRISM; nothing is stored"),
        AuthMethod("entra_password", "Microsoft Entra ID (user and password)"),
        AuthMethod("entra_integrated", "Microsoft Entra ID (integrated)", False, False,
                   "Uses the signed-in Entra ID account on a joined machine"),
    ), (
        Option("odbc_driver", "ODBC driver", "ODBC Driver 18 for SQL Server",
               ("ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server"),
               "Installed with Microsoft's ODBC driver for SQL Server"),
        Option("encrypt", "Encrypt", "yes", ("yes", "no", "strict")),
        Option("trust_server_certificate", "Trust server certificate", "no", ("no", "yes"),
               "yes only for test servers with a self-signed certificate"),
    ), "Needs pyodbc and Microsoft's ODBC Driver 17 or 18 for SQL Server."),
    DbType("oracle", "Oracle Database", "oracledb", "oracledb", 1521, "Service name", (
        PASSWORD,
        AuthMethod("wallet", "Oracle wallet (mTLS)", True, True,
                   "Wallet folder below; the password is the database user's"),
    ), (
        Option("wallet_dir", "Wallet folder", "", (), "Folder holding tnsnames.ora and ewallet.pem (wallet sign-in)"),
    ), "python-oracledb thin mode: no Oracle client install needed."),
    DbType("postgresql", "PostgreSQL", "psycopg", "psycopg[binary]", 5432, "Database", (
        PASSWORD,
        AuthMethod("kerberos", "Kerberos (GSSAPI)", True, False, "Uses your Kerberos ticket; nothing is stored"),
    ), (
        Option("sslmode", "SSL mode", "prefer", ("disable", "prefer", "require", "verify-full")),
    )),
    DbType("mysql", "MySQL / MariaDB", "pymysql", "pymysql", 3306, "Database", (PASSWORD,), (),
           "Pure Python driver."),
    DbType("teradata", "Teradata Vantage", "teradatasql", "teradatasql", 1025, "Default database", (
        AuthMethod("td2", "Teradata (TD2) user and password"),
        AuthMethod("ldap", "LDAP user and password"),
        AuthMethod("krb5", "Kerberos", False, False, "Uses your Kerberos or Windows sign-in; nothing is stored"),
    ), (), "teradatasql includes its own driver; no Teradata Tools and Utilities needed."),
    DbType("sqlite", "SQLite file", "sqlite3", "", None, "File path", (
        AuthMethod("none", "No sign-in", False, False),
    ), (), "Built into Python. Used by the sample database.", file_based=True),
)}


def db_types() -> list[dict[str, Any]]:
    return [t.view() for t in DB_TYPES.values()]


# Form fields <-> URL --------------------------------------------------------------------------------

@dataclass
class Details:
    db_type: str
    host: str = ""
    port: int | None = None
    database: str = ""
    auth: str = ""
    username: str = ""
    password: str = ""
    options: dict[str, str] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        """Everything except the password, to refill the form."""
        return {"db_type": self.db_type, "host": self.host, "port": self.port, "database": self.database,
                "auth": self.auth, "username": self.username, "password_set": bool(self.password),
                "options": dict(self.options)}


def _auth(t: DbType, name: str) -> AuthMethod:
    match = next((a for a in t.auth if a.name == name), None) if name else t.auth[0]
    if match is None:
        raise DbConnectionError(f"{t.label} does not support sign-in {name!r}; use one of "
                                f"{', '.join(a.name for a in t.auth)}")
    return match


def build_url(d: Details) -> str:
    """Validate the form fields and build the connection URL kept in .env."""
    t = DB_TYPES.get(d.db_type)
    if t is None:
        raise DbConnectionError(f"unknown database type {d.db_type!r}")
    if t.file_based:
        path = d.database.strip().replace("\\", "/")
        if not path:
            raise DbConnectionError("enter the path of the SQLite file")
        return f"sqlite:///{path}" if not re.match(r"^(/|[A-Za-z]:/)", path) else (
            f"sqlite:////{path.lstrip('/')}" if path.startswith("/") else f"sqlite:///{path}")
    auth = _auth(t, d.auth)
    host = d.host.strip()
    if not host or not re.fullmatch(r"[A-Za-z0-9._\-\\]+", host):
        raise DbConnectionError("enter a host name or address (letters, digits, dots, dashes; an instance as host\\name)")
    if d.port is not None and not 0 < int(d.port) < 65536:
        raise DbConnectionError("port must be between 1 and 65535")
    if auth.needs_user and not d.username.strip():
        raise DbConnectionError(f"{auth.label} needs a user name")
    if auth.needs_password and not d.password:
        raise DbConnectionError(f"{auth.label} needs a password")
    if t.name == "oracle" and not d.database.strip():
        raise DbConnectionError("enter the Oracle service name")
    user = ""
    if auth.needs_user:
        user = quote(d.username.strip(), safe="")
        if auth.needs_password:
            user += ":" + quote(d.password, safe="")
        user += "@"
    port = f":{int(d.port)}" if d.port else ""
    allowed = {o.name for o in t.options}
    params = {"auth": auth.name, **{k: v for k, v in d.options.items() if k in allowed and v not in (None, "")}}
    return f"{t.name}://{user}{quote(host, safe='.-_')}{port}/{quote(d.database.strip(), safe='')}?{urlencode(params)}"


def parse_url(url: str) -> Details:
    """The form fields of a URL built by build_url (the password is kept, but public() hides it)."""
    text = (url or "").strip()
    if text.lower().startswith("jdbc:"):
        text = text[5:]
    scheme = text.partition(":")[0].lower()
    if scheme == "sqlite":
        target = text.partition(":")[2]
        path = target[3:] if target.startswith("///") else target
        return Details("sqlite", database=path, auth="none")
    if scheme not in DB_TYPES:
        raise DbConnectionError(f"not a {', '.join(DB_TYPES)} URL")
    parts = urlsplit(text)
    params = dict(parse_qsl(parts.query))
    userinfo, _, hostport = parts.netloc.rpartition("@")
    user, _, password = userinfo.partition(":")
    host, _, port = hostport.partition(":")
    return Details(db_type=scheme, host=unquote(host), port=int(port) if port.isdigit() else None,
                   database=unquote(parts.path.lstrip("/")), auth=params.pop("auth", ""),
                   username=unquote(user), password=unquote(password), options=params)


# Drivers --------------------------------------------------------------------------------------------

def _import(module: str, package: str):
    try:
        return importlib.import_module(module)
    except ImportError as exc:
        raise DbConnectionError(f"this database type needs {package}: run  python -m pip install {package}") from exc


class _CatalogDriver:
    """A DB-API driver that reads table and column metadata with catalog queries."""

    name = ""
    label = ""
    paramstyle = "?"
    tables_sql = ""
    columns_sql = ""   # params: schema, table -> name, type, precision, scale, nullable ('Y'/'YES'/1)
    pk_sql = ""        # params: schema, table -> column name, position

    def details(self, target: str) -> Details:
        return parse_url(f"{self.name}:{target}")

    def connect(self, target: str, root: Path) -> Any:
        d = self.details(target)
        try:
            return self.open(d)
        except DbConnectionError:
            raise
        except Exception as exc:  # noqa: BLE001 - every vendor library has its own error classes
            raise DbConnectionError(f"{self.label} connection failed: {exc}") from exc

    def open(self, d: Details) -> Any:  # pragma: no cover - per vendor
        raise NotImplementedError

    def _rows(self, conn: Any, sql: str, params: tuple = ()) -> list[tuple]:
        cur = conn.cursor()
        cur.execute(sql, params) if params else cur.execute(sql)
        return [tuple(r) for r in cur.fetchall()]

    def list_tables(self, conn: Any) -> list[TableInfo]:
        return [TableInfo(str(s).strip(), str(t).strip(), "view" if str(k).strip().upper().startswith("V") else "table")
                for s, t, k in self._rows(conn, self.tables_sql)]

    def type_name(self, name: str, precision: Any, scale: Any) -> str:
        n = str(name).strip()
        if precision is not None and n.lower() in ("decimal", "numeric", "number"):
            return f"{n}({int(precision)},{int(scale or 0)})"
        return n

    def describe(self, conn: Any, schema: str, table: str) -> list[ColumnInfo]:
        p = self.paramstyle
        cols = self._rows(conn, self.columns_sql.format(p=p), (schema, table))
        if not cols:
            raise DbConnectionError(f"table {schema}.{table} not found")
        pk = {str(c).strip(): int(pos) for c, pos in self._rows(conn, self.pk_sql.format(p=p), (schema, table))}
        return [ColumnInfo(str(n).strip(), self.type_name(t, prec, sc), str(nul).strip().upper() in ("Y", "YES", "1", "TRUE"),
                           pk.get(str(n).strip())) for n, t, prec, sc, nul in cols]

    def quote(self, name: str) -> str:
        return _ansi_quote(name)

    def placeholder(self) -> str:
        return self.paramstyle

    def describe_target(self, target: str) -> str:
        d = self.details(target)
        port = f":{d.port}" if d.port else ""
        return f"{d.host}{port}/{d.database} ({d.auth or 'default'} sign-in)"


_INFO_TABLES = ("SELECT table_schema, table_name, table_type FROM information_schema.tables "
                "WHERE table_schema NOT IN ('information_schema', 'pg_catalog', 'mysql', 'performance_schema', 'sys') "
                "ORDER BY table_schema, table_name")
_INFO_COLUMNS = ("SELECT column_name, data_type, numeric_precision, numeric_scale, is_nullable "
                 "FROM information_schema.columns WHERE table_schema = {p} AND table_name = {p} ORDER BY ordinal_position")
_INFO_PK = ("SELECT k.column_name, k.ordinal_position FROM information_schema.table_constraints c "
            "JOIN information_schema.key_column_usage k ON k.constraint_name = c.constraint_name "
            "AND k.table_schema = c.table_schema AND k.table_name = c.table_name "
            "WHERE c.constraint_type = 'PRIMARY KEY' AND c.table_schema = {p} AND c.table_name = {p}")


class PostgresDriver(_CatalogDriver):
    name, label, paramstyle = "postgresql", "PostgreSQL", "%s"
    tables_sql, columns_sql, pk_sql = _INFO_TABLES, _INFO_COLUMNS, _INFO_PK
    limit_style = "limit"

    def stream_cursor(self, conn: Any) -> Any:
        """A server-side (named) cursor: rows arrive in batches instead of all at once on execute."""
        cur = conn.cursor(name=f"prism_extract_{id(conn)}")
        cur.itersize = 5000
        return cur

    def open(self, d: Details) -> Any:
        psycopg = _import("psycopg", "psycopg[binary]")
        kwargs: dict[str, Any] = {"host": d.host, "port": d.port or 5432, "dbname": d.database, "user": d.username,
                                  "sslmode": d.options.get("sslmode", "prefer"), "connect_timeout": 15}
        if d.auth == "kerberos":
            kwargs["gssencmode"] = "prefer"
        else:
            kwargs["password"] = d.password
        conn = psycopg.connect(**kwargs)
        conn.read_only = True
        return conn


class MySqlDriver(_CatalogDriver):
    name, label, paramstyle = "mysql", "MySQL", "%s"
    tables_sql, columns_sql, pk_sql = _INFO_TABLES, _INFO_COLUMNS, _INFO_PK
    limit_style = "limit"

    def stream_cursor(self, conn: Any) -> Any:
        """An unbuffered cursor (SSCursor): the default pymysql cursor reads the whole result into memory."""
        import pymysql.cursors  # type: ignore[import-not-found]

        return conn.cursor(pymysql.cursors.SSCursor)

    def open(self, d: Details) -> Any:
        pymysql = _import("pymysql", "pymysql")
        return pymysql.connect(host=d.host, port=d.port or 3306, user=d.username, password=d.password,
                               database=d.database or None, connect_timeout=15)

    def quote(self, name: str) -> str:
        return "`" + name.replace("`", "``") + "`"


class OracleDriver(_CatalogDriver):
    name, label, paramstyle = "oracle", "Oracle", ":1"
    limit_style = "fetch_first"

    def stream_cursor(self, conn: Any) -> Any:
        cur = conn.cursor()
        cur.arraysize = 5000  # rows per round trip; oracledb streams the rest
        return cur

    def exact_cursor(self, conn: Any) -> Any:
        """oracledb returns a number with decimals as a float, which keeps about 15 digits of a total."""
        oracledb = _import("oracledb", "oracledb")
        cur = conn.cursor()
        cur.outputtypehandler = lambda c, meta: (c.var(Decimal, arraysize=c.arraysize)
                                                 if meta.type_code is oracledb.DB_TYPE_NUMBER else None)
        return cur

    _system = ("SYS", "SYSTEM", "XDB", "MDSYS", "CTXSYS", "OUTLN", "DBSNMP", "APPQOSSYS", "AUDSYS", "GSMADMIN_INTERNAL",
               "LBACSYS", "OJVMSYS", "ORDSYS", "ORDDATA", "WMSYS", "DVSYS", "OLAPSYS")
    tables_sql = ("SELECT owner, table_name, 'TABLE' FROM all_tables WHERE owner NOT IN ({0}) "
                  "UNION ALL SELECT owner, view_name, 'VIEW' FROM all_views WHERE owner NOT IN ({0}) ORDER BY 1, 2"
                  ).format(", ".join(f"'{s}'" for s in _system))
    columns_sql = ("SELECT column_name, data_type, data_precision, data_scale, nullable FROM all_tab_columns "
                   "WHERE owner = :1 AND table_name = :2 ORDER BY column_id")
    pk_sql = ("SELECT cc.column_name, cc.position FROM all_constraints c JOIN all_cons_columns cc "
              "ON cc.owner = c.owner AND cc.constraint_name = c.constraint_name "
              "WHERE c.constraint_type = 'P' AND c.owner = :1 AND c.table_name = :2")

    def describe(self, conn: Any, schema: str, table: str) -> list[ColumnInfo]:
        cols = self._rows(conn, self.columns_sql, (schema, table))
        if not cols:
            raise DbConnectionError(f"table {schema}.{table} not found")
        pk = {c: int(pos) for c, pos in self._rows(conn, self.pk_sql, (schema, table))}
        return [ColumnInfo(n, self.type_name(t, prec, sc), nul == "Y", pk.get(n)) for n, t, prec, sc, nul in cols]

    def open(self, d: Details) -> Any:
        oracledb = _import("oracledb", "oracledb")
        kwargs: dict[str, Any] = {"user": d.username, "password": d.password,
                                  "dsn": f"{d.host}:{d.port or 1521}/{d.database}"}
        if d.auth == "wallet":
            folder = d.options.get("wallet_dir", "")
            if not folder:
                raise DbConnectionError("wallet sign-in needs the wallet folder")
            kwargs.update(config_dir=folder, wallet_location=folder)
        return oracledb.connect(**kwargs)

    def placeholder(self) -> str:
        return ":1"


class TeradataDriver(_CatalogDriver):
    name, label, paramstyle = "teradata", "Teradata", "?"
    limit_style = "top"
    tables_sql = ("SELECT DatabaseName, TableName, TableKind FROM DBC.TablesV WHERE TableKind IN ('T', 'O', 'V') "
                  "AND DatabaseName NOT IN ('DBC', 'SYSLIB', 'SYSUDTLIB', 'SYSSPATIAL', 'TD_SYSFNLIB', 'SystemFe', "
                  "'SYSBAR', 'SYSJDBC', 'SYSXML', 'TDStats', 'TD_SERVER_DB', 'TDQCD', 'dbcmngr', 'LockLogShredder') "
                  "ORDER BY 1, 2")
    columns_sql = ("SELECT ColumnName, ColumnType, DecimalTotalDigits, DecimalFractionalDigits, Nullable "
                   "FROM DBC.ColumnsV WHERE DatabaseName = ? AND TableName = ? ORDER BY ColumnId")
    pk_sql = ("SELECT ColumnName, ColumnPosition FROM DBC.IndicesV WHERE DatabaseName = ? AND TableName = ? "
              "AND IndexType = 'K'")
    _types = {"CV": "VARCHAR", "CF": "CHAR", "CO": "CLOB", "I": "INTEGER", "I1": "TINYINT", "I2": "SMALLINT",
              "I8": "BIGINT", "D": "DECIMAL", "N": "NUMBER", "F": "FLOAT", "DA": "DATE", "TS": "TIMESTAMP",
              "SZ": "TIMESTAMP", "AT": "TIME", "BF": "BYTE", "BV": "VARBYTE"}

    def type_name(self, name: str, precision: Any, scale: Any) -> str:
        return super().type_name(self._types.get(str(name).strip(), str(name).strip()), precision, scale)

    def open(self, d: Details) -> Any:
        teradatasql = _import("teradatasql", "teradatasql")
        kwargs: dict[str, Any] = {"host": d.host, "logmech": d.auth.upper() or "TD2"}
        if d.port:
            kwargs["dbs_port"] = str(d.port)
        if d.database:
            kwargs["database"] = d.database
        if d.auth != "krb5":
            kwargs.update(user=d.username, password=d.password)
        return teradatasql.connect(**kwargs)


class SqlServerDriver(OdbcDriver):
    """SQL Server through pyodbc and Microsoft's ODBC driver; metadata from ODBC catalog calls."""

    name = "sqlserver"
    label = "SQL Server"
    limit_style = "top"

    def connection_string(self, d: Details) -> str:
        server = d.host + (f",{d.port}" if d.port else "")
        parts = [f"Driver={{{d.options.get('odbc_driver', 'ODBC Driver 18 for SQL Server')}}}", f"Server={server}"]
        if d.database:
            parts.append(f"Database={d.database}")
        if d.auth == "windows":
            parts.append("Trusted_Connection=yes")
        elif d.auth == "entra_integrated":
            parts.append("Authentication=ActiveDirectoryIntegrated")
        else:
            if d.auth == "entra_password":
                parts.append("Authentication=ActiveDirectoryPassword")
            parts += [f"UID={d.username}", "PWD={" + d.password.replace("}", "}}") + "}"]
        parts.append(f"Encrypt={d.options.get('encrypt', 'yes')}")
        parts.append(f"TrustServerCertificate={d.options.get('trust_server_certificate', 'no')}")
        parts.append("ApplicationIntent=ReadOnly")
        return ";".join(parts)

    def connect(self, target: str, root: Path) -> Any:
        d = parse_url(f"sqlserver:{target}")
        return super().connect(self.connection_string(d), root)

    def describe_target(self, target: str) -> str:
        d = parse_url(f"sqlserver:{target}")
        return f"{d.host}{f':{d.port}' if d.port else ''}/{d.database} ({d.auth or 'sql'} sign-in)"


for _driver in (SqlServerDriver(), OracleDriver(), PostgresDriver(), MySqlDriver(), TeradataDriver()):
    DRIVERS[_driver.name] = _driver
