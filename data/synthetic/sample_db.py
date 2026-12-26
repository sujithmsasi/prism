"""Synthetic sample database for the jdbc connector (D49, D60): SQLite files, seeded, generic names only.

Builds a small payments database (APS) so the jdbc flow runs on a laptop with no database server:

    finance.db        main file (empty; the URL points here)
    finance.aps.db    schema aps: onetimetransaction and paninfo (in PRISM, matching the aps specs generated
                      by catalog_seed.py column for column) plus three tables that are NOT in PRISM yet, to try
                      Import tables

    python -m data.synthetic.sample_db                 # (re)build under data/synthetic/out/sample_db/
    python -m data.synthetic.sample_db --changes       # update, add and remove some rows (next day's extract)
    python -m data.synthetic.sample_db --copy-to PRISM_APS_URL
                                                       # copy every table to the PostgreSQL or MySQL database
                                                       # whose URL that env var (or .env) holds (D99)

--copy-to lets the jdbc connector be tried against a real database server, for example a small cloud database
for a test. It drops and recreates each sample table there, so run it again after --changes to give the
server the next day's rows. It writes only synthetic data, and only to the schemas the sample uses.
"""

from __future__ import annotations

import argparse
import itertools
import random
import sqlite3
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from data.synthetic.catalog_seed import APS_SCHEMA, AUDIT, JDBC_TABLES
from prism.core.spec import parse_type

SEED = 44
STEM = "finance"
DEFAULT_DIR = Path(__file__).resolve().parent / "out" / "sample_db"
SAMPLE_URL = "sqlite:///data/synthetic/out/sample_db/finance.db"  # relative to the repo root
AMOUNT = "decimal(18,2)"

# More APS tables for the Import tables demo: (description, key, columns) like catalog_seed.JDBC_TABLES
APS_EXTRA: dict[str, tuple[str, list[str], list[tuple[str, str, bool, str | None]]]] = {
    "recurringtransaction": ("Recurring card payments", ["recurring_id"], [
        ("recurring_id", "bigint", True, None), ("pan_id", "bigint", True, None),
        ("merchant_account", "string", True, None), ("frequency", "string", True, None),
        ("currency_code", "string", True, None), ("amount", AMOUNT, True, None),
        ("next_run_date", "date", True, None), ("status", "string", True, None)]),
    "chargeback": ("Disputed card transactions", ["chargeback_id"], [
        ("chargeback_id", "bigint", True, None), ("transaction_id", "bigint", True, None),
        ("reason_code", "string", True, None), ("currency_code", "string", True, None),
        ("amount", AMOUNT, True, None), ("raised_date", "date", True, None), ("status", "string", True, None)]),
    "merchantinfo": ("Merchant accounts", ["merchant_id"], [
        ("merchant_id", "int", True, None), ("merchant_account", "string", True, None),
        ("merchant_name", "string", True, None), ("country_code", "string", True, None),
        ("is_active", "boolean", True, None)]),
}

CURRENCIES = ["EUR", "USD", "GBP", "SEK", "NOK", "DKK", "CHF", "PLN", "JPY", "AUD"]
COUNTRIES = ["NL", "DE", "GB", "US", "FR", "ES", "SE", "IT"]
CHOICES = {
    "status": ["open", "approved", "posted", "paid", "closed"],
    "account_type": ["asset", "liability", "equity", "income", "expense"],
    "journal_source": ["manual", "payables", "receivables", "payroll", "treasury"],
    "payment_method": ["sepa", "wire", "card"],
    "segment": ["enterprise", "mid_market", "small_business"],
    "rate_type": ["spot", "month_end", "average"],
    "manager_role": ["controller", "finance_manager", "cfo_office"],
    "transaction_type": ["sale", "sale", "sale", "refund"],
    "card_scheme": ["visa", "mastercard", "amex"],
    "frequency": ["monthly", "weekly", "yearly"],
    "reason_code": ["fraud", "not_received", "duplicate", "not_as_described"],
}
ROWS = {"merchantinfo": 10}
FIXED_TABLES: set[str] = set()  # reference lists that "Simulate source changes" leaves alone
DEFAULT_ROWS = 40
START = datetime(2026, 1, 5, 8, 0, 0)


def all_tables() -> dict[str, dict[str, tuple[str, list[str], list[tuple[str, str, bool, str | None]]]]]:
    tables = {schema: dict(t) for schema, t in JDBC_TABLES.items()}
    tables[APS_SCHEMA] = {**tables.get(APS_SCHEMA, {}), **APS_EXTRA}
    return tables


def _columns(spec_cols: list[tuple[str, str, bool, str | None]]) -> list[tuple[str, str, bool]]:
    return [(n, t, r) for n, t, r, _ in spec_cols] + [(n, t, r) for n, t, r, _ in AUDIT]


def _ddl_type(spec_type: str) -> str:
    kind, p, s = parse_type(spec_type)
    return {"string": "VARCHAR(100)", "int": "INT", "bigint": "BIGINT", "boolean": "BOOLEAN", "date": "DATE",
            "timestamp": "TIMESTAMP"}.get(kind) or f"DECIMAL({p},{s})"


def _radix(name: str) -> int:
    return len(CURRENCIES) if "currency" in name else 3


def _key_values(key: list[str], types: dict[str, str], j: int) -> dict[str, object]:
    """Unique key values for row index j (mixed radix over the key columns)."""
    out: dict[str, object] = {}
    rest = j
    for name in reversed(key[1:]):
        rest, digit = divmod(rest, _radix(name))
        out[name] = _key_value(name, types[name], digit)
    out[key[0]] = _key_value(key[0], types[key[0]], rest)
    return out


def _key_value(name: str, type_name: str, n: int) -> object:
    kind = parse_type(type_name)[0]
    if kind in ("int", "bigint"):
        return n + 1
    if kind == "date":
        return (START.date() + timedelta(days=n)).isoformat()
    if "currency" in name:
        return CURRENCIES[n % len(CURRENCIES)]
    return f"{name.removesuffix('_code').upper()[:4]}{n + 1:04d}"


def _value(table: str, name: str, type_name: str, j: int, rng: random.Random) -> object:
    kind, _, scale = parse_type(type_name)
    if name == "pan_token":
        return f"tok_{rng.getrandbits(48):012x}"  # a token, never a card number
    if name == "psp_reference":
        return f"PSP{rng.randint(10**11, 10**12 - 1)}"
    if name == "merchant_account":
        return rng.choice(["MerchantEU", "MerchantUK", "MerchantUS"])
    if name == "expiry_month":
        return rng.randint(1, 12)
    if name == "expiry_year":
        return rng.randint(2027, 2031)
    if name in CHOICES:
        return rng.choice(CHOICES[name])
    if "currency" in name:
        return rng.choice(CURRENCIES[:4])
    if "country" in name:
        return rng.choice(COUNTRIES)
    if kind in ("int", "bigint"):
        if name.endswith("_id"):
            return rng.randint(1, 10 if "merchant" in name else 40)
        bounds = {"fiscal_year": (2026, 2026), "period_number": (1, 12), "level": (1, 4), "days_due": (14, 60),
                  "minor_units": (2, 2)}.get(name, (1, 12))
        return rng.randint(*bounds)
    if kind == "decimal":
        if "rate" in name and "percent" not in name:
            return str(Decimal(str(rng.uniform(0.5, 1.5))).quantize(Decimal(1).scaleb(-scale)))
        if "percent" in name:
            return str(Decimal(rng.choice([0, 6, 9, 12.5, 19, 20, 21, 25])).quantize(Decimal(1).scaleb(-scale)))
        return str(Decimal(rng.uniform(25, 25000)).quantize(Decimal(1).scaleb(-scale)))
    if kind == "boolean":
        return 1 if rng.random() < 0.85 else 0
    if kind == "date":
        return (START.date() + timedelta(days=rng.randint(0, 300))).isoformat()
    if kind == "timestamp":
        return (START + timedelta(hours=j * 3 + rng.randint(0, 2))).strftime("%Y-%m-%d %H:%M:%S")
    label = table.replace("_", " ")
    if name.endswith("_name") or name == "account_label":
        return f"{label.title()} {j + 1}"
    if name in ("description", "line_description", "status_reason"):
        return f"Synthetic {label} {j + 1}"
    if "number" in name or "ref" in name or name.endswith("_code"):
        return f"{name.split('_')[0].upper()[:3]}-{100000 + j}"
    return f"{name}_{j + 1}"


def _row(table: str, key: list[str], cols: list[tuple[str, str, bool]], j: int, rng: random.Random,
         now: datetime | None = None) -> dict[str, object]:
    types = {n: t for n, t, _ in cols}
    row: dict[str, object] = dict(_key_values(key, types, j))
    for name, type_name, required in cols:
        if name in row:
            continue
        if not required and rng.random() < 0.1:
            row[name] = None
            continue
        row[name] = _value(table, name, type_name, j, rng)
    created = START + timedelta(hours=j * 3)
    row["created_at"] = created.strftime("%Y-%m-%d %H:%M:%S")
    row["updated_at"] = (now or created + timedelta(minutes=rng.randint(0, 600))).strftime("%Y-%m-%d %H:%M:%S")
    return row


def _insert(conn: sqlite3.Connection, schema: str, table: str, rows: list[dict[str, object]]) -> None:
    if not rows:
        return
    names = list(rows[0])
    sql = (f'INSERT INTO "{schema}"."{table}" ({", ".join(names)}) '
           f'VALUES ({", ".join("?" for _ in names)})')
    conn.executemany(sql, [tuple(r[n] for n in names) for r in rows])


def _open(out_dir: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(out_dir / f"{STEM}.db")
    for schema in all_tables():
        conn.execute(f"ATTACH DATABASE ? AS \"{schema}\"", (str(out_dir / f"{STEM}.{schema}.db"),))
    return conn


def write_sample_db(out_dir: str | Path = DEFAULT_DIR, seed: int = SEED) -> Path:
    """Rebuild the sample database from scratch; returns the main file. Same seed, same data."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob(f"{STEM}*.db"):
        old.unlink()
    rng = random.Random(seed)
    conn = _open(out_dir)
    try:
        for schema, tables in all_tables().items():
            for table, (_, key, spec_cols) in tables.items():
                cols = _columns(spec_cols)
                defs = [f"{n} {_ddl_type(t)}{' NOT NULL' if r else ''}" for n, t, r in cols]
                defs.append(f"PRIMARY KEY ({', '.join(key)})")
                conn.execute(f'CREATE TABLE "{schema}"."{table}" ({", ".join(defs)})')
                count = ROWS.get(table, DEFAULT_ROWS)
                _insert(conn, schema, table, [_row(table, key, cols, j, rng) for j in range(count)])
        conn.commit()
    finally:
        conn.close()
    return out_dir / f"{STEM}.db"


def ensure_sample_db(out_dir: str | Path = DEFAULT_DIR) -> Path:
    main = Path(out_dir) / f"{STEM}.db"
    return main if main.exists() and (Path(out_dir) / f"{STEM}.{APS_SCHEMA}.db").exists() else write_sample_db(out_dir)


def apply_changes(out_dir: str | Path = DEFAULT_DIR, seed: int | None = None,
                  now: datetime | None = None) -> dict[str, dict[str, int]]:
    """Simulate a day in the source: in each table, update two rows, add two new ones and remove one.

    Updated and new rows get updated_at = now. The aps tables are full extracts, so the next run sees the
    updates and inserts as changed and new versions and closes the removed key in the datalake.
    Returns {"schema.table": {"updated": n, "inserted": n, "deleted": n}}.
    """
    out_dir = Path(ensure_sample_db(out_dir)).parent
    now = (now or datetime.now()).replace(microsecond=0)
    rng = random.Random(seed if seed is not None else int(now.timestamp()))
    summary: dict[str, dict[str, int]] = {}
    conn = _open(out_dir)
    try:
        for schema, tables in all_tables().items():
            for table, (_, key, spec_cols) in tables.items():
                cols = _columns(spec_cols)
                count = conn.execute(f'SELECT COUNT(*) FROM "{schema}"."{table}"').fetchone()[0]
                if table in FIXED_TABLES:
                    continue
                editable = [n for n, t, r in cols if n not in key and n not in ("created_at", "updated_at")
                            and parse_type(t)[0] in ("decimal", "string")]
                keys = conn.execute(f'SELECT {", ".join(key)} FROM "{schema}"."{table}" '
                                    f'ORDER BY RANDOM() LIMIT 2').fetchall()
                types = {n: t for n, t, _ in cols}
                for kv in keys:
                    col = rng.choice(editable) if editable else None
                    sets = ["updated_at = ?"]
                    params: list[object] = [now.strftime("%Y-%m-%d %H:%M:%S")]
                    if col:
                        sets.insert(0, f"{col} = ?")
                        params.insert(0, _value(table, col, types[col], count, rng))
                    where = " AND ".join(f"{k} = ?" for k in key)
                    conn.execute(f'UPDATE "{schema}"."{table}" SET {", ".join(sets)} WHERE {where}', (*params, *kv))
                changed = set(keys)
                taken = set(conn.execute(f'SELECT {", ".join(key)} FROM "{schema}"."{table}"'))  # with the row that goes
                gone = conn.execute(f'SELECT {", ".join(key)} FROM "{schema}"."{table}" ORDER BY RANDOM() LIMIT 3'
                                    ).fetchall()
                gone = [g for g in gone if g not in changed][:1]
                where = " AND ".join(f"{k} = ?" for k in key)
                for kv in gone:
                    conn.execute(f'DELETE FROM "{schema}"."{table}" WHERE {where}', kv)
                # Rows were removed before, so the number of rows can be the number of a row that is still there
                free = (j for j in itertools.count(count)
                        if tuple(map(_key_values(key, types, j).get, key)) not in taken)
                new = [_row(table, key, cols, j, rng, now) for j in itertools.islice(free, 2)]
                _insert(conn, schema, table, new)
                summary[f"{schema}.{table}"] = {"updated": len(keys), "inserted": len(new), "deleted": len(gone)}
        conn.commit()
    finally:
        conn.close()
    return summary


COPY_TYPES = ("postgresql", "mysql")


def _copy_value(spec_type: str, value: object) -> object:
    """A SQLite value as the Python type the server column takes (SQLite keeps booleans as 0/1 and times as text)."""
    if value is None:
        return None
    kind = parse_type(spec_type)[0]
    if kind == "boolean":
        return bool(value)
    if kind == "decimal":
        return Decimal(str(value))
    if kind == "date":
        return date.fromisoformat(str(value)[:10])
    if kind == "timestamp":
        return datetime.fromisoformat(str(value))
    return value


def _server_connection(url: str):
    """A writable DB-API connection for a PostgreSQL or MySQL URL as PRISM keeps it in .env."""
    from prism.connectors.jdbc.drivers import DbConnectionError
    from prism.connectors.jdbc.vendors import _import, parse_url

    d = parse_url(url)
    if d.db_type not in COPY_TYPES:
        raise DbConnectionError(f"--copy-to supports {' and '.join(COPY_TYPES)} URLs, not {d.db_type}")
    if d.db_type == "postgresql":
        psycopg = _import("psycopg", "psycopg[binary]")
        return d, psycopg.connect(host=d.host, port=d.port or 5432, dbname=d.database, user=d.username,
                                  password=d.password, sslmode=d.options.get("sslmode", "prefer"),
                                  connect_timeout=15)
    pymysql = _import("pymysql", "pymysql")
    return d, pymysql.connect(host=d.host, port=d.port or 3306, user=d.username, password=d.password,
                              database=d.database or None, connect_timeout=15)


def copy_to_server(url: str, out_dir: str | Path = DEFAULT_DIR) -> dict[str, int]:
    """Copy every sample table to a PostgreSQL or MySQL server: each schema is created when missing (a MySQL
    schema is a database), each table dropped and recreated with the sample's column types and primary key, then
    filled with the local rows. Returns {"schema.table": rows}."""
    out_dir = Path(ensure_sample_db(out_dir)).parent
    d, target = _server_connection(url)
    q = (lambda n: f"`{n}`") if d.db_type == "mysql" else (lambda n: f'"{n}"')
    source = _open(out_dir)
    copied: dict[str, int] = {}
    try:
        cur = target.cursor()
        for schema, tables in all_tables().items():
            cur.execute(f"CREATE {'DATABASE' if d.db_type == 'mysql' else 'SCHEMA'} IF NOT EXISTS {q(schema)}")
            for table, (_, key, spec_cols) in tables.items():
                cols = _columns(spec_cols)
                defs = [f"{q(n)} {_ddl_type(t)}{' NOT NULL' if r else ''}" for n, t, r in cols]
                defs.append(f"PRIMARY KEY ({', '.join(q(k) for k in key)})")
                name = f"{q(schema)}.{q(table)}"
                cur.execute(f"DROP TABLE IF EXISTS {name}")
                cur.execute(f"CREATE TABLE {name} ({', '.join(defs)})")
                names = [n for n, _, _ in cols]
                rows = source.execute(f'SELECT {", ".join(names)} FROM "{schema}"."{table}" '
                                      f'ORDER BY {", ".join(key)}').fetchall()
                values = [tuple(_copy_value(t, v) for (_, t, _), v in zip(cols, row)) for row in rows]
                if values:
                    cur.executemany(f"INSERT INTO {name} ({', '.join(q(n) for n in names)}) "
                                    f"VALUES ({', '.join(['%s'] * len(names))})", values)
                copied[f"{schema}.{table}"] = len(values)
        target.commit()
    finally:
        source.close()
        target.close()
    return copied


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=str(DEFAULT_DIR), help="output folder")
    parser.add_argument("--changes", action="store_true", help="update and add rows in an existing database")
    parser.add_argument("--copy-to", metavar="ENV_VAR",
                        help="copy every table to the PostgreSQL or MySQL database whose URL this env var or .env "
                             "holds (for example PRISM_APS_URL)")
    args = parser.parse_args(argv)
    if args.copy_to:
        from prism.core import local_systems
        from prism.core.config import load_settings

        url = local_systems.env_value(load_settings(), args.copy_to)[0]
        if not url:
            print(f"{args.copy_to} is not set in the environment or in .env", file=sys.stderr)
            return 2
        try:
            copied = copy_to_server(url, args.out)
        except Exception as exc:  # a missing library, a refused sign-in, a host that cannot be reached
            print(f"could not copy to {args.copy_to}: {exc}", file=sys.stderr)
            return 2
        for name, rows in copied.items():
            print(f"copied {name}: {rows} rows")
        return 0
    if args.changes:
        summary = apply_changes(args.out)
        print(f"changed {len(summary)} tables: {sum(s['updated'] for s in summary.values())} rows updated, "
              f"{sum(s['inserted'] for s in summary.values())} rows added, "
              f"{sum(s['deleted'] for s in summary.values())} rows removed")
    else:
        path = write_sample_db(args.out)
        print(f"wrote {path} and {len(all_tables())} schema files; connection URL: {SAMPLE_URL}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
