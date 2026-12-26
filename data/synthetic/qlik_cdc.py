"""Synthetic Qlik Replicate change files for the fin system's payment_in_transit object (D61).

The files follow the layout of a Qlik Replicate change table (__ct): the header__ columns first, then the table's
columns. header__change_seq is the commit time (YYYYMMDDHHmmSShh) followed by a 19-digit change number, and an
update is preceded by its before-image (header__operation BEFOREIMAGE, header__change_oper B) carrying the same
change number. Synthetic only: generic references, no real payments.

    python -m data.synthetic.qlik_cdc            # write both files under data/synthetic/out/qlik_cdc/

File 1 inserts eight payments. File 2, a day later, updates three of them (one twice), deletes one and inserts two
more (one of them updated again in the same file).
"""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_DIR = Path(__file__).resolve().parent / "out" / "qlik_cdc"
HEADERS = ["header__change_seq", "header__change_oper", "header__change_mask", "header__stream_position",
           "header__operation", "header__transaction_id", "header__timestamp"]
COLUMNS = ["payment_id", "payment_reference", "legal_entity_code", "bank_account_id", "currency_code", "amount",
           "transit_status", "value_date", "expected_settlement_date"]
FILES = {
    "initial": "payment_in_transit__ct_20261129T080000.csv",
    "changes": "payment_in_transit__ct_20261130T080000.csv",
}
OPER = {"INSERT": "I", "UPDATE": "U", "DELETE": "D", "BEFOREIMAGE": "B"}
DAY1 = datetime(2026, 11, 29, 7, 30, tzinfo=timezone.utc)
DAY2 = datetime(2026, 11, 30, 7, 30, tzinfo=timezone.utc)


def _payment(pid: int, status: str = "initiated", amount: str | None = None) -> dict[str, str]:
    currency = ["EUR", "GBP", "USD", "SEK"][pid % 4]
    return {
        "payment_id": str(pid), "payment_reference": f"PIT-{2026_0000 + pid}", "legal_entity_code": f"LE{pid % 3 + 1:02d}",
        "bank_account_id": str(pid % 5 + 1), "currency_code": currency,
        "amount": amount or f"{1000 + pid * 137.25:.2f}", "transit_status": status,
        "value_date": "2026-11-28", "expected_settlement_date": "2026-12-02",
    }


class _Feed:
    def __init__(self, start_change: int):
        self.change = start_change
        self.rows: list[dict[str, str]] = []

    def add(self, op: str, at: datetime, data: dict[str, str], txn: int, *, before: dict[str, str] | None = None):
        self.change += 1 if op != "UPDATE" or before is None else 2
        seq = f"{at:%Y%m%d%H%M%S}{at.microsecond // 10000:02d}{self.change:019d}"
        if before is not None:  # the before-image carries the same change number as its update
            self.rows.append(self._row(seq, "BEFOREIMAGE", at, before, txn))
        self.rows.append(self._row(seq, op, at, data, txn))

    def _row(self, seq: str, op: str, at: datetime, data: dict[str, str], txn: int) -> dict[str, str]:
        return {"header__change_seq": seq, "header__change_oper": OPER[op],
                "header__change_mask": "" if op == "BEFOREIMAGE" else ("01" if op == "DELETE" else "FF01"),
                "header__stream_position": f"{self.change:016X}", "header__operation": op,
                "header__transaction_id": f"{txn:032X}", "header__timestamp": at.strftime("%Y-%m-%d %H:%M:%S.%f"),
                **data}


def feeds() -> dict[str, list[dict[str, str]]]:
    day1 = _Feed(1000)
    for pid in range(1, 9):
        day1.add("INSERT", DAY1 + timedelta(minutes=pid), _payment(pid), txn=100 + pid)
    day2 = _Feed(day1.change)
    t = DAY2
    day2.add("UPDATE", t, _payment(1, "in_transit"), 201, before=_payment(1))
    day2.add("UPDATE", t + timedelta(minutes=1), _payment(2, "in_transit"), 202, before=_payment(2))
    day2.add("UPDATE", t + timedelta(minutes=2), _payment(3, "in_transit"), 203, before=_payment(3))
    day2.add("UPDATE", t + timedelta(minutes=30), _payment(3, "settled"), 204, before=_payment(3, "in_transit"))
    day2.add("DELETE", t + timedelta(minutes=31), _payment(4), 205)
    day2.add("INSERT", t + timedelta(minutes=32), _payment(9), 206)
    day2.add("INSERT", t + timedelta(minutes=33), _payment(10), 207)
    day2.add("UPDATE", t + timedelta(minutes=34), _payment(10, amount="2400.00"), 208, before=_payment(10))
    return {"initial": day1.rows, "changes": day2.rows}


def write_files(out_dir: str | Path = DEFAULT_DIR) -> dict[str, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name, rows in feeds().items():
        path = out_dir / FILES[name]
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=HEADERS + COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        paths[name] = path
    return paths


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=str(DEFAULT_DIR), help="output folder")
    args = parser.parse_args(argv)
    for name, path in write_files(args.out).items():
        print(f"{name}: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
