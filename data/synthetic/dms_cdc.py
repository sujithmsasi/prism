"""Synthetic AWS DMS files for the treasury system's bank_transfer object (D98).

The files follow what an AWS DMS task with an Amazon S3 target writes for one table, with the endpoint's
defaults: no header row (AddColumnName false), and full-load rows without the Op column (IncludeOpForFullLoad
false). The endpoint here also sets TimestampColumnName dms_commit_ts, and a transformation rule adds
transact_seq from $AR_H_CHANGE_SEQ, which DMS leaves empty during the full load. Each change row is laid out as

    Op, dms_commit_ts, <table columns>, transact_seq

and each full-load row the same without Op. PRISM reads a file without a header by the spec's column order, so a
spec for another endpoint lists its columns in that endpoint's order. Synthetic only: generic references.

    python -m data.synthetic.dms_cdc                    # CSV files under data/synthetic/out/dms_cdc/
    python -m data.synthetic.dms_cdc --format parquet   # the same rows as Parquet, with column names

The full load (LOAD00000001) inserts six transfers. The change file, a day later, updates three of them (one
twice), deletes one and inserts two more (one of them updated again in the same file).
"""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_DIR = Path(__file__).resolve().parent / "out" / "dms_cdc"
OP, COMMIT_TS, SEQ = "Op", "dms_commit_ts", "transact_seq"
COLUMNS = ["transfer_id", "transfer_reference", "debit_account_id", "credit_account_id", "currency_code", "amount",
           "transfer_status", "requested_date", "executed_at"]
FILES = {
    "full_load": "LOAD00000001",
    "changes": "20261130-080512345",
}
FULL_LOAD_AT = datetime(2026, 11, 29, 6, 0, 0, 125000, tzinfo=timezone.utc)
DAY2 = datetime(2026, 11, 30, 7, 30, tzinfo=timezone.utc)


def _transfer(tid: int, status: str = "requested", amount: str | None = None,
              executed: datetime | None = None) -> dict[str, str]:
    return {
        "transfer_id": str(tid), "transfer_reference": f"TRF-{2026_0000 + tid}",
        "debit_account_id": str(tid % 4 + 1), "credit_account_id": str(tid % 4 + 11),
        "currency_code": ["EUR", "GBP", "USD", "SEK"][tid % 4],
        "amount": amount or f"{2500 + tid * 310.40:.2f}", "transfer_status": status,
        "requested_date": "2026-11-28",
        "executed_at": executed.strftime("%Y-%m-%d %H:%M:%S.%f") if executed else "",
    }


def _seq(at: datetime, change: int) -> str:
    """$AR_H_CHANGE_SEQ: 16 digits of commit time and a 19-digit change number, 35 digits that only increase."""
    return f"{at:%Y%m%d%H%M%S}{at.microsecond // 10000:02d}{change:019d}"


def feeds() -> dict[str, list[dict[str, str]]]:
    """Rows per file, keyed by column name. Full-load rows have no Op and an empty transact_seq."""
    stamp = FULL_LOAD_AT.strftime("%Y-%m-%d %H:%M:%S.%f")
    full = [{COMMIT_TS: stamp, **_transfer(tid), SEQ: ""} for tid in range(1, 7)]
    changes: list[dict[str, str]] = []
    change = 5000

    def add(op: str, minutes: int, data: dict[str, str]) -> None:
        nonlocal change
        change += 1
        at = DAY2 + timedelta(minutes=minutes)
        changes.append({OP: op, COMMIT_TS: at.strftime("%Y-%m-%d %H:%M:%S.%f"), **data, SEQ: _seq(at, change)})

    add("U", 0, _transfer(1, "approved"))
    add("U", 1, _transfer(2, "approved"))
    add("U", 2, _transfer(3, "approved"))
    add("U", 30, _transfer(3, "executed", executed=DAY2 + timedelta(minutes=30)))
    add("D", 31, _transfer(4))  # DMS writes the row as it was before the delete
    add("I", 32, _transfer(7))
    add("I", 33, _transfer(8))
    add("U", 34, _transfer(8, amount="4100.00"))
    return {"full_load": full, "changes": changes}


def layout(name: str) -> list[str]:
    """Column order of a file: a full-load file has no Op column."""
    return ([] if name == "full_load" else [OP]) + [COMMIT_TS] + COLUMNS + [SEQ]


def write_files(out_dir: str | Path = DEFAULT_DIR, fmt: str = "csv") -> dict[str, Path]:
    """Write both files as headerless CSV (the DMS default) or as Parquet with column names."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name, rows in feeds().items():
        cols = layout(name)
        path = out_dir / f"{FILES[name]}.{fmt}"
        if fmt == "csv":
            with path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh, lineterminator="\n")
                writer.writerows([[r[c] for c in cols] for r in rows])
        elif fmt == "parquet":
            import pyarrow as pa
            import pyarrow.parquet as pq

            # DMS writes STRING for its added columns; empty values are nulls in Parquet
            table = pa.table({c: pa.array([r[c] or None for r in rows], pa.string()) for c in cols})
            pq.write_table(table, path)
        else:
            raise ValueError(f"format must be csv or parquet, not {fmt!r}")
        paths[name] = path
    return paths


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=str(DEFAULT_DIR), help="output folder")
    parser.add_argument("--format", choices=("csv", "parquet"), default="csv")
    args = parser.parse_args(argv)
    for name, path in write_files(args.out, args.format).items():
        print(f"{name}: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
