"""Seeded generator for a synthetic payout summary file, used to demo onboarding a new object.

A made-up layout (not an Adyen report): one row per payout. Every value is invented.
"""

from __future__ import annotations

import csv
import random
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

PAYOUT_HEADER = [
    "Merchant Account", "Payout Reference", "Payout Date", "Batch Number", "Currency",
    "Gross Amount", "Fees", "Net Amount", "Status", "Bank Account",
]
STATUSES = ["Paid", "Paid", "Paid", "Pending", "Failed"]


def payout_file_name(batch: int) -> str:
    return f"payout_summary_batch_{batch}.csv"


DEMO_DIR = "data/demo"
DEMO_V1 = "payouts_v1.csv"
DEMO_V2 = "payouts_v2_new_column.csv"
DEMO_NEW_COLUMN = "Bank Country"


def write_payouts(out_dir: str | Path, batch: int = 501, rows: int = 25, seed: int = 11,
                  file_name: str | None = None, extra_column: str | None = None) -> Path:
    rng = random.Random(seed + batch)
    start = datetime(2026, 11, 20, 6, 0, 0)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / (file_name or payout_file_name(batch))
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(PAYOUT_HEADER + ([extra_column] if extra_column else []))
        for i in range(rows):
            gross = Decimal(rng.randint(5_000, 900_000)) / 100
            fees = (gross * Decimal("0.018")).quantize(Decimal("0.01"))
            w.writerow([
                rng.choice(["DemoStoreEU", "DemoStoreOnline"]),
                f"PO{batch:04d}{i:05d}",
                (start + timedelta(hours=6 * i)).strftime("%Y-%m-%d %H:%M:%S"),
                batch,
                rng.choice(["EUR", "EUR", "GBP", "USD"]),
                f"{gross:.2f}",
                f"{fees:.2f}",
                f"{gross - fees:.2f}",
                rng.choice(STATUSES),
                f"XX00 DEMO {rng.randint(1000, 9999)}",
            ] + ([rng.choice(["NL", "DE", "GB", "US"])] if extra_column else []))
    return path


def write_demo_pair(out_dir: str | Path = DEMO_DIR) -> tuple[Path, Path]:
    """The two-file pipeline demo: the first schema, then a later file with one extra column."""
    v1 = write_payouts(out_dir, batch=601, rows=20, file_name=DEMO_V1)
    v2 = write_payouts(out_dir, batch=602, rows=20, file_name=DEMO_V2, extra_column=DEMO_NEW_COLUMN)
    return v1, v2


if __name__ == "__main__":
    for p in write_demo_pair():
        print(p)
