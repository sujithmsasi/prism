"""Rows that wait in staging (D212): a load can stop there, and the next load takes them to the datalake.

Each batch that passed its staging tests and is not in the datalake yet is noted in run control (`staging_waiting`). A live
mart reads the datalake with these rows over it, so it shows new rows before the datalake has them (docs/live-mart.md).
"""

from __future__ import annotations

from typing import Any

from prism.connectors.file_csv.connector import OP_BEFORE_IMAGE
from prism.core.config import Settings
from prism.core.run_control import RunControl, object_key
from prism.core.spec import ObjectSpec

OP_DELETE = "D"
BATCH_NO, ROW_NO = "prism_batch_no", "prism_row_no"  # the order in which the waiting rows arrived
TRIES = 5


class CannotWait(ValueError):
    """Why a load cannot stop at staging."""


class KeepsChanging(Exception):
    """Loads of the object ran all the time while PRISM read its waiting rows."""


class RowsGone(Exception):
    """The staging table does not have the rows of a waiting batch any more."""

    def __init__(self, batch: dict[str, Any], table: str):
        super().__init__(f"The waiting rows of {batch['file']} are no longer in {table}. Run the object again.")


# Which loads can wait -------------------------------------------------------------------------------------------------

def why_not(spec: ObjectSpec) -> str | None:
    """Why the rows of this object cannot wait in staging. None when they can."""
    kind = spec.source.connector
    if spec.is_json or spec.has_lists:
        return "One JSON file fills more than one table, and these load together."
    full = spec.load_mode == "full_file" or kind == "jdbc" and spec.source.extract == "full"
    if kind in ("cdc", "file_csv", "jdbc") and not full:
        return None
    if kind == "jdbc":
        return "Each extract reads the full table, so only the datalake load can find the deleted rows."
    if kind == "file_csv":
        return "Each file is a full copy of the table, so only the datalake load can find the deleted rows."
    return "PRISM can keep only rows of files, change files and databases in staging for now."


def check(spec: ObjectSpec, *, force: bool = False, sample: str | None = None) -> None:
    """Raise CannotWait when a load of this kind cannot stop at staging."""
    if why := why_not(spec):
        raise CannotWait(f"{spec.object} cannot load to staging only. {why}")
    if force:
        raise CannotWait("Reprocess loads rows again that the datalake already has, so it cannot stop at staging.")
    if sample == "extract_full":
        raise CannotWait("A full re-extract reads all rows again, so it cannot stop at staging.")


# The list of waiting batches ------------------------------------------------------------------------------------------

def batches(settings: Settings, spec: ObjectSpec, engine: str | None = None) -> list[dict[str, Any]]:
    """The waiting batches of an object, oldest first. `engine`: the name of one engine, such as local_iceberg."""
    return RunControl(settings.warehouse).waiting(object_key(spec), engine)


def in_datalake(settings: Settings, engine: Any, spec: ObjectSpec, batch_id: str | None) -> bool:
    """An earlier try took this waiting batch to the datalake, and a later step of it stopped."""
    again = any(b["batch_id"] == batch_id and b["tries"] > 1 for b in batches(settings, spec, engine.name))
    return again and engine.count_datalake_batch(spec, batch_id) > 0


def note(rows: int) -> str:
    return f"{rows:,} {'row waits' if rows == 1 else 'rows wait'} in staging"


# What a live mart reads -----------------------------------------------------------------------------------------------

def pinned(engine: Any, spec: ObjectSpec, found: list[dict[str, Any]]) -> tuple[Any, Any, bool]:
    """The datalake table of one moment, the rows of these waiting batches, and if some datalake rows have no current flag."""
    return engine.live_parts(spec, found)


def read(settings: Settings, engine: Any, spec: ObjectSpec) -> tuple[Any, Any, bool] | None:
    """What `pinned` gives, so that no row counts twice and none is missing. None when no row waits.

    A load takes a batch off the list only when it is done, and before the next one starts. So when the list is the same after
    the read, the datalake has all other batches, and at most the first of these. That one changes nothing when it comes over the
    datalake again."""
    for _ in range(TRIES):
        before = batches(settings, spec, engine.name)
        if not before:
            return None
        try:
            found = pinned(engine, spec, before)
        except RowsGone:
            if batches(settings, spec, engine.name) == before:
                raise
            continue  # the load is done with them
        if batches(settings, spec, engine.name) == before:
            return found
    raise KeepsChanging(f"Loads of {spec.object} ran all the time while PRISM read its waiting rows. Run this again.")


def current_rows_sql(settings: Settings, spec: ObjectSpec, lake: list[str], staged: list[str], blanks: bool = False) -> str:
    """The rows that the datalake would show after the next load: one SQL over `__lake` and `__waiting` (DuckDB, which Spark
    gets through sqlglot). `lake` and `staged` are the columns that each one has. `blanks`: some datalake rows have no current flag, because
    the table kept every row for a while. Then their keys can have an older current row too. It gives the columns that a model reads: those
    of the spec, the batch id and the load time."""
    c, s = settings.col, settings.scd2
    batch, loaded, rh, op = c("batch_id"), c("load_timestamp"), c("record_hash"), c("op_type")
    cols = [x.name for x in spec.in_datalake().columns if x.name in lake or x.name in staged] + [batch, loaded]

    def pick(have: list[str], alias: str = "") -> str:
        return ", ".join(f'{alias}"{x}"' if x in have else f'NULL AS "{x}"' for x in cols)

    names = ", ".join(f'"{x}"' for x in cols)
    flag = settings.scd2_flags["current"].replace("'", "''")
    now = f'(l."{s("is_current")}" IS NULL OR l."{s("is_current")}" = \'{flag}\')'
    versions = s("is_current") in lake  # the table as it is: the history in the spec can be newer than its last load
    if spec.datalake.history == "append":  # it keeps every row, and a model reads the newest one of each key
        key = ", ".join(f'"{k}"' for k in spec.key)
        return f"""
SELECT {names} FROM (
  SELECT *, ROW_NUMBER() OVER (PARTITION BY {key} ORDER BY "{loaded}" DESC, {BATCH_NO} DESC, {ROW_NO} DESC) AS prism_n
  FROM (SELECT {pick(lake, "l.")}, 0 AS {BATCH_NO}, 0 AS {ROW_NO} FROM __lake AS l{f" WHERE {now}" if versions else ""}
        UNION ALL SELECT {pick(staged)}, {BATCH_NO}, {ROW_NO} FROM __waiting) AS every_row
) AS numbered WHERE prism_n = 1"""

    seq = spec.source.sequence_column if spec.source.connector == "cdc" else None
    table = "__lake" if versions else f"""(
  SELECT *, '{flag}' AS "{s("is_current")}" FROM (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY key_hash ORDER BY "{loaded}" DESC) AS prism_new FROM __lake) AS every_row
  WHERE prism_new = 1)"""
    also = f' UNION SELECT key_hash FROM __lake WHERE "{s("is_current")}" IS NULL' if versions and blanks else ""
    none = "CAST(NULL AS BIGINT)"
    if seq:  # every change of the source
        arrived = f"SELECT *, 1 AS prism_n FROM __waiting WHERE \"{op}\" IS NULL OR \"{op}\" <> '{OP_BEFORE_IMAGE}'"
        lake_seq, wait_seq, first = f'l."{seq}"', f'w."{seq}"', f'l."{seq}" DESC NULLS LAST'
    else:  # the last row of a key in each batch
        arrived = f"SELECT *, ROW_NUMBER() OVER (PARTITION BY key_hash, {BATCH_NO} ORDER BY {ROW_NO} DESC) AS prism_n FROM __waiting"
        lake_seq, wait_seq, first = none, none, f'l."{loaded}" DESC'
    place, back = (f"{BATCH_NO}{down}, prism_seq{down} NULLS {'LAST' if not down else 'FIRST'}, {ROW_NO}{down}" for down in ("", " DESC"))
    return f"""
WITH arrived AS (SELECT * FROM ({arrived}) AS numbered WHERE prism_n = 1),
touched AS (SELECT DISTINCT key_hash FROM arrived{also}),
known AS (
  SELECT * FROM (
    SELECT {pick(lake, "l.")}, l.key_hash, l."{rh}" AS prism_hash, {lake_seq} AS prism_seq, NOT {now} AS prism_gone,
           ROW_NUMBER() OVER (PARTITION BY l.key_hash ORDER BY CASE WHEN {now} THEN 0 ELSE 1 END, l."{loaded}" DESC, {first}) AS prism_n
    FROM {table} AS l JOIN touched AS t ON l.key_hash = t.key_hash
    WHERE {now} OR l."{op}" = '{OP_DELETE}') AS numbered
  WHERE prism_n = 1),
steps AS (
  SELECT {names}, key_hash, prism_hash, prism_seq, prism_gone, 0 AS {BATCH_NO}, 0 AS {ROW_NO} FROM known
  UNION ALL
  SELECT {pick(staged, "w.")}, w.key_hash, w."{rh}", {wait_seq}, COALESCE(w."{op}" = '{OP_DELETE}', FALSE), w.{BATCH_NO}, w.{ROW_NO}
  FROM arrived AS w),
real AS (  -- the datalake leaves out a delete of a key that is not there, and keeps no sequence of it
  SELECT * FROM (SELECT *, LAG(prism_gone) OVER (PARTITION BY key_hash ORDER BY {place}) AS prism_none FROM steps) AS every_step
  WHERE {BATCH_NO} = 0 OR NOT prism_gone OR NOT COALESCE(prism_none, TRUE)),
parts AS (  -- a row without a sequence, such as one of a full load, counts as it comes, and the sequences start again after it
  SELECT *, SUM(CASE WHEN {BATCH_NO} > 0 AND prism_seq IS NULL THEN 1 ELSE 0 END)
              OVER (PARTITION BY key_hash ORDER BY {place} ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS prism_part FROM real),
ranked AS (
  SELECT *, MAX(prism_seq) OVER (PARTITION BY key_hash, prism_part ORDER BY {place}
                                 ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS prism_top FROM parts),
marked AS (  -- a change at or below the highest sequence before it is one that the datalake leaves out (D205)
  SELECT *, LAG(prism_hash) OVER (PARTITION BY key_hash ORDER BY {place}) AS hash_before,
         LAG(prism_gone) OVER (PARTITION BY key_hash ORDER BY {place}) AS gone_before
  FROM ranked WHERE {BATCH_NO} = 0 OR prism_seq IS NULL OR prism_top IS NULL OR prism_seq > prism_top),
versions AS (  -- a row equal to the one before it makes no new version
  SELECT *, ROW_NUMBER() OVER (PARTITION BY key_hash ORDER BY {back}) AS prism_last FROM marked
  WHERE prism_gone OR gone_before IS NULL OR gone_before OR hash_before IS DISTINCT FROM prism_hash)
SELECT {pick(lake, "l.")} FROM {table} AS l
WHERE {now} AND NOT EXISTS (SELECT 1 FROM touched AS t WHERE t.key_hash = l.key_hash)
UNION ALL
SELECT {names} FROM versions WHERE prism_last = 1 AND NOT prism_gone"""
