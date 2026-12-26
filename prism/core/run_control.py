"""Run control, load state, audit counts and control results (docs/run-control-and-controls.md, D63, D64).

Locally the tables live in one SQLite file beside the warehouse (`warehouse/_prism/run_control.db`, standard
library only). In AWS the same tables go to the metadata database; the columns are the ones in the design doc.

- object_registry: a generated object_id per `domain.system.object`, never reused, so a rename keeps history.
- run_control: one row per run (business date, run type, attempt, status, engine, spec and runner version).
- load_state: one row per object, hop and engine (last Iceberg snapshot id processed, last business date).
- table_audit: rows in, inserted, updated, deleted, unchanged, totals and snapshot id per layer and run.
- control_result: one row per check or control per run, with its severity and status.
- day_check: the last end of day check of each table and business date (D204), its lines as JSON.
- staging_rejected: staging snapshots of batches that stopped at staging, so the datalake never reads them.
- staging_waiting: batches that passed their staging tests and wait for the datalake load (D212).
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from prism.core.spec import ObjectSpec

RUNNER_VERSION = "0.1.0"
HOP_STAGING_TO_DATALAKE = "staging_to_datalake"

SCHEMA = """
CREATE TABLE IF NOT EXISTS object_registry (
    object_id TEXT PRIMARY KEY,
    object_key TEXT NOT NULL UNIQUE,
    load_pattern TEXT,
    active_spec_version INTEGER,
    registered_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS run_control (
    run_id TEXT PRIMARY KEY,
    object_id TEXT NOT NULL,
    object_key TEXT NOT NULL,
    etl_business_date TEXT,
    run_type TEXT,
    attempt INTEGER,
    status TEXT,
    engine TEXT,
    spec_version INTEGER,
    runner_version TEXT,
    started_at TEXT,
    finished_at TEXT,
    batch_ids TEXT,
    source_file TEXT,
    message TEXT
);
CREATE TABLE IF NOT EXISTS load_state (
    object_id TEXT NOT NULL,
    hop TEXT NOT NULL,
    engine TEXT NOT NULL,
    extract_mode TEXT,
    watermark_column TEXT,
    last_watermark_value TEXT,
    last_snapshot_id INTEGER,
    last_business_date TEXT,
    updated_at TEXT,
    run_id TEXT,
    PRIMARY KEY (object_id, hop, engine)
);
CREATE TABLE IF NOT EXISTS table_audit (
    run_id TEXT NOT NULL,
    object_id TEXT NOT NULL,
    layer TEXT NOT NULL,
    etl_business_date TEXT,
    rows_in INTEGER,
    inserted INTEGER,
    updated INTEGER,
    deleted INTEGER,
    unchanged INTEGER,
    total_rows INTEGER,
    current_rows INTEGER,
    snapshot_id INTEGER
);
CREATE TABLE IF NOT EXISTS control_result (
    run_id TEXT NOT NULL,
    object_id TEXT NOT NULL,
    layer TEXT,
    name TEXT,
    severity TEXT,
    status TEXT,
    detail TEXT
);
CREATE TABLE IF NOT EXISTS staging_rejected (
    object_id TEXT NOT NULL,
    engine TEXT NOT NULL,
    snapshot_id INTEGER NOT NULL,
    batch_id TEXT,
    PRIMARY KEY (object_id, engine, snapshot_id)
);
CREATE TABLE IF NOT EXISTS staging_waiting (
    place INTEGER PRIMARY KEY AUTOINCREMENT,
    object_id TEXT NOT NULL,
    engine TEXT NOT NULL,
    batch_id TEXT NOT NULL UNIQUE,
    file TEXT,
    file_hash TEXT,
    rows INTEGER,
    etl_business_date TEXT,
    staged_at TEXT,
    snapshot_id INTEGER,
    watermark TEXT,
    tries INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS day_check (
    domain TEXT NOT NULL,
    layer TEXT NOT NULL,
    name TEXT NOT NULL,
    business_date TEXT NOT NULL,
    table_name TEXT,
    word TEXT,
    detail TEXT,
    engine TEXT,
    checked_at TEXT,
    PRIMARY KEY (domain, layer, name, business_date)
);
"""


def object_key(spec: ObjectSpec) -> str:
    return f"{spec.domain}.{spec.source.system}.{spec.object}"


def load_pattern(spec: ObjectSpec) -> str:
    """The load pattern the spec picks (design doc, "Load patterns")."""
    if spec.source.connector == "cdc":
        return "cdc_apply"
    if spec.datalake.history == "append":
        return "append"
    if spec.load_mode == "full_file" or getattr(spec.source, "extract", None) == "full":
        return "full_snapshot"
    if getattr(spec.source, "extract", None) == "incremental":
        return "incremental"
    return "scd2"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class RunControl:
    def __init__(self, warehouse: Path):
        self.path = warehouse / "_prism" / "run_control.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        # A connection per call, closed straight away: Windows keeps open files locked.
        with closing(sqlite3.connect(self.path, timeout=30)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    # Registry ------------------------------------------------------------------------------------
    def object_id(self, spec: ObjectSpec) -> str:
        key = object_key(spec)
        with self._db() as db:
            row = db.execute("SELECT object_id FROM object_registry WHERE object_key = ?", (key,)).fetchone()
            if row:
                db.execute("UPDATE object_registry SET load_pattern = ?, active_spec_version = ?, updated_at = ? "
                           "WHERE object_id = ?", (load_pattern(spec), spec.spec_version, _now(), row["object_id"]))
                return row["object_id"]
            oid = uuid.uuid4().hex
            db.execute("INSERT INTO object_registry VALUES (?, ?, ?, ?, ?, ?)",
                       (oid, key, load_pattern(spec), spec.spec_version, _now(), _now()))
            return oid

    # Load state ----------------------------------------------------------------------------------
    def load_state(self, object_id: str, hop: str, engine: str) -> dict[str, Any] | None:
        with self._db() as db:
            row = db.execute("SELECT * FROM load_state WHERE object_id = ? AND hop = ? AND engine = ?",
                             (object_id, hop, engine)).fetchone()
            return dict(row) if row else None

    def set_load_state(self, object_id: str, hop: str, engine: str, **fields: Any) -> None:
        current = self.load_state(object_id, hop, engine) or {"object_id": object_id, "hop": hop, "engine": engine}
        current.update(fields, updated_at=_now())
        cols = ["object_id", "hop", "engine", "extract_mode", "watermark_column", "last_watermark_value",
                "last_snapshot_id", "last_business_date", "updated_at", "run_id"]
        with self._db() as db:
            db.execute(f"INSERT OR REPLACE INTO load_state ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                       [current.get(c) for c in cols])

    def reject_snapshot(self, object_id: str, engine: str, snapshot_id: int, batch_id: str) -> None:
        with self._db() as db:
            db.execute("INSERT OR IGNORE INTO staging_rejected VALUES (?, ?, ?, ?)",
                       (object_id, engine, snapshot_id, batch_id))

    def rename_key(self, old_key: str, new_key: str) -> None:
        """A source system was renamed (D75): the object keeps its id and run history under its new key. Spark
        load state is cleared because the Spark tables were dropped."""
        with self._db() as db:
            row = db.execute("SELECT object_id FROM object_registry WHERE object_key = ?", (old_key,)).fetchone()
            if row is None or db.execute("SELECT 1 FROM object_registry WHERE object_key = ?", (new_key,)).fetchone():
                return
            db.execute("UPDATE object_registry SET object_key = ?, updated_at = ? WHERE object_id = ?",
                       (new_key, _now(), row["object_id"]))
            db.execute("UPDATE run_control SET object_key = ? WHERE object_id = ?", (new_key, row["object_id"]))
            db.execute("DELETE FROM load_state WHERE object_id = ? AND engine = 'spark_iceberg'", (row["object_id"],))
            db.execute("DELETE FROM staging_rejected WHERE object_id = ? AND engine = 'spark_iceberg'",
                       (row["object_id"],))

    def forget_object(self, key: str) -> None:
        """An object was deleted (D72): drop its load state and rejected snapshots, so an object onboarded again
        under the same name starts clean. The registry row and run history stay (object ids are never reused)."""
        with self._db() as db:
            row = db.execute("SELECT object_id FROM object_registry WHERE object_key = ?", (key,)).fetchone()
            if row:
                db.execute("DELETE FROM load_state WHERE object_id = ?", (row["object_id"],))
                db.execute("DELETE FROM staging_rejected WHERE object_id = ?", (row["object_id"],))
                db.execute("DELETE FROM staging_waiting WHERE object_id = ?", (row["object_id"],))

    def rejected_snapshots(self, object_id: str, engine: str) -> set[int]:
        with self._db() as db:
            rows = db.execute("SELECT snapshot_id FROM staging_rejected WHERE object_id = ? AND engine = ?",
                              (object_id, engine)).fetchall()
            return {r["snapshot_id"] for r in rows}

    # Rows that wait in staging (D212) ------------------------------------------------------------
    def add_waiting(self, object_id: str, engine: str, **batch: Any) -> None:
        cols = ["batch_id", "file", "file_hash", "rows", "etl_business_date", "staged_at", "snapshot_id"]
        with self._db() as db:
            db.execute(f"INSERT INTO staging_waiting (object_id, engine, {', '.join(cols)}) "
                       f"VALUES (?, ?, {', '.join('?' for _ in cols)})", [object_id, engine, *(batch.get(c) for c in cols)])

    def waiting(self, key: str, engine: str | None = None) -> list[dict[str, Any]]:
        """The waiting batches of an object (its object_key), in the order in which they came."""
        with self._db() as db:
            rows = db.execute("SELECT w.* FROM staging_waiting w JOIN object_registry o ON o.object_id = w.object_id "
                              "WHERE o.object_key = ? ORDER BY w.place", (key,)).fetchall()
            return [dict(r) for r in rows if engine is None or r["engine"] == engine]

    def try_waiting(self, batch_id: str) -> None:
        """A load of this batch starts."""
        with self._db() as db:
            db.execute("UPDATE staging_waiting SET tries = tries + 1 WHERE batch_id = ?", (batch_id,))

    def not_waiting(self, batch_id: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM staging_waiting WHERE batch_id = ?", (batch_id,))

    def set_waiting_watermark(self, batch_id: str, watermark: str) -> None:
        """Where the next extract of a database starts once this batch, the last of its extract, is loaded."""
        with self._db() as db:
            db.execute("UPDATE staging_waiting SET watermark = ? WHERE batch_id = ?", (watermark, batch_id))

    def forget_waiting_watermarks(self, batch_id: str) -> None:
        """This batch did not load well, so no extract may start after it: the next one reads its rows again."""
        with self._db() as db:
            db.execute("UPDATE staging_waiting SET watermark = NULL WHERE (object_id, engine) IN "
                       "(SELECT object_id, engine FROM staging_waiting WHERE batch_id = ?)", (batch_id,))

    # Runs ----------------------------------------------------------------------------------------
    def run_type(self, object_id: str, business_date: date, *, reprocess: bool, run_id: str | None = None) -> tuple[str, int]:
        """manual, reprocess or backfill (an earlier business date than the last one loaded), and the attempt
        number for this business date. `run_id`: a run that can be recorded already, and then keeps its number."""
        with self._db() as db:
            known = db.execute("SELECT attempt FROM run_control WHERE run_id = ?", (run_id or "",)).fetchone()
            last = db.execute("SELECT MAX(etl_business_date) AS d FROM run_control WHERE object_id = ? AND "
                              "status = 'succeeded'", (object_id,)).fetchone()["d"]
            attempt = known["attempt"] if known else db.execute(
                "SELECT COUNT(*) AS n FROM run_control WHERE object_id = ? AND etl_business_date = ?",
                (object_id, business_date.isoformat())).fetchone()["n"] + 1
        if reprocess:
            return "reprocess", attempt
        if last and business_date.isoformat() < last:
            return "backfill", attempt
        return "manual", attempt

    def record_run(self, run: dict[str, Any], audits: list[dict[str, Any]], controls: list[dict[str, Any]]) -> None:
        cols = ["run_id", "object_id", "object_key", "etl_business_date", "run_type", "attempt", "status", "engine",
                "spec_version", "runner_version", "started_at", "finished_at", "batch_ids", "source_file", "message"]
        audit_cols = ["run_id", "object_id", "layer", "etl_business_date", "rows_in", "inserted", "updated",
                      "deleted", "unchanged", "total_rows", "current_rows", "snapshot_id"]
        control_cols = ["run_id", "object_id", "layer", "name", "severity", "status", "detail"]
        run = {**run, "batch_ids": json.dumps(run.get("batch_ids") or [])}
        with self._db() as db:
            for table in ("table_audit", "control_result"):  # a batch that waited is recorded again when it loads (D212)
                db.execute(f"DELETE FROM {table} WHERE run_id = ?", (run["run_id"],))
            db.execute(f"INSERT OR REPLACE INTO run_control VALUES ({', '.join('?' for _ in cols)})",
                       [run.get(c) for c in cols])
            db.executemany(f"INSERT INTO table_audit VALUES ({', '.join('?' for _ in audit_cols)})",
                           [[a.get(c) for c in audit_cols] for a in audits])
            db.executemany(f"INSERT INTO control_result VALUES ({', '.join('?' for _ in control_cols)})",
                           [[c.get(k) for k in control_cols] for c in controls])

    def runs(self, object_id: str | None = None) -> list[dict[str, Any]]:
        with self._db() as db:
            q = "SELECT * FROM run_control" + (" WHERE object_id = ?" if object_id else "") + " ORDER BY started_at"
            return [dict(r) for r in db.execute(q, (object_id,) if object_id else ())]

    # End of day check (D204) ---------------------------------------------------------------------
    def save_day_check(self, domain: str, result: dict[str, Any]) -> None:
        """Keep one table's result. A second check of the same business date replaces the first."""
        detail = {k: result.get(k) for k in ("reason", "moved", "keys", "lines")}
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO day_check VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (domain, result["layer"], result["name"], result["business_date"], result["table"], result["word"],
                        json.dumps(detail), result["engine"], result["checked_at"]))

    def day_checks(self, domain: str, first: str = "", last: str = "9999") -> list[dict[str, Any]]:
        """Kept results between two business dates, oldest first."""
        with self._db() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM day_check WHERE domain = ? AND business_date BETWEEN ? AND ? "
                                                "ORDER BY business_date, name", (domain, first, last))]
        return [{**r, **json.loads(r.pop("detail"))} for r in rows]

    def rename_day_checks(self, domain: str, old: str, new: str, table_name: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM day_check WHERE domain = ? AND layer = 'datalake' AND name = ?", (domain, new))
            db.execute("UPDATE day_check SET name = ?, table_name = ? WHERE domain = ? AND layer = 'datalake' AND name = ?",
                       (new, table_name, domain, old))

    def forget_day_checks(self, domain: str, name: str, layer: str = "datalake") -> None:
        with self._db() as db:
            db.execute("DELETE FROM day_check WHERE domain = ? AND layer = ? AND name = ?", (domain, layer, name))

    def table(self, name: str, run_id: str | None = None) -> list[dict[str, Any]]:
        if name not in ("table_audit", "control_result", "load_state", "object_registry", "staging_rejected", "day_check",
                        "staging_waiting"):
            raise ValueError(f"unknown run control table {name!r}")
        with self._db() as db:
            if run_id:
                return [dict(r) for r in db.execute(f"SELECT * FROM {name} WHERE run_id = ?", (run_id,))]
            return [dict(r) for r in db.execute(f"SELECT * FROM {name}")]


def audits_from_result(result: Any, object_id: str, extras: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """table_audit rows for staging, datalake and base from a run's counts and the engine's table totals."""
    rows = result.rows
    common = {"run_id": result.batch_id, "object_id": object_id, "etl_business_date": result.etl_business_date}
    out = []
    if "staging" in rows:
        out.append({**common, "layer": "staging", "rows_in": rows.get("file"), "inserted": rows["staging"],
                    **extras.get("staging", {})})
    if "datalake" in rows:
        out.append({**common, "layer": "datalake", "rows_in": rows.get("staging"),
                    "inserted": rows.get("datalake_inserted", rows["datalake"]),
                    "updated": rows.get("datalake_updated", 0), "deleted": rows.get("datalake_deleted", 0),
                    "unchanged": rows.get("datalake_skipped", 0), **extras.get("datalake", {})})
    if "base_inserted" in rows:
        out.append({**common, "layer": "base", "rows_in": rows.get("datalake"), "inserted": rows["base_inserted"],
                    "updated": rows.get("base_updated", 0), "deleted": rows.get("base_deleted", 0),
                    "unchanged": rows.get("base_skipped", 0), **extras.get("base", {})})
    return out


def controls_from_result(result: Any, object_id: str) -> list[dict[str, Any]]:
    return [{"run_id": result.batch_id, "object_id": object_id, "layer": c.layer, "name": c.name,
             "severity": "fail" if c.blocking else "warn", "status": c.status, "detail": c.detail}
            for c in result.checks]
