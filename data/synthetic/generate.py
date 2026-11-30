"""Seeded generator for synthetic Adyen Settlement details report files.

Follows Adyen's public report format. Every value is made up: merchant accounts, references and amounts.
Run: python -m data.synthetic.generate --out data/synthetic/out
"""

from __future__ import annotations

import argparse
import csv
import random
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

HEADER = [
    "Company Account", "Merchant Account", "Psp Reference", "Merchant Reference", "Payment Method",
    "Creation Date", "TimeZone", "Type", "Modification Reference", "Gross Currency", "Gross Debit (GC)",
    "Gross Credit (GC)", "Exchange Rate", "Net Currency", "Net Debit (NC)", "Net Credit (NC)",
    "Commission (NC)", "Markup (NC)", "Scheme Fees (NC)", "Interchange (NC)", "Payment Method Variant",
    "Modification Merchant Reference", "Batch Number",
]
EXTRA_COLUMN = "Acquirer Reference"
COMPANY = "DemoCompanyCOM"
MERCHANTS = ["DemoStoreEU", "DemoStoreOnline"]
METHODS = [("visa", "visacredit"), ("mc", "mccredit"), ("amex", "amex"), ("ideal", "ideal")]
CENT = Decimal("0.01")


def _money(value: Decimal) -> str:
    return str(value.quantize(CENT, rounding=ROUND_HALF_UP))


def _psp(rng: random.Random) -> str:
    return "".join(rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(16))


def generate_batch(batch_number: int, rows: int = 40, seed: int = 7, merchant: str = MERCHANTS[0]) -> list[dict[str, str]]:
    """Rows for one batch: mostly Settled, some Refunded, Chargeback and Fee rows, one balancing MerchantPayout."""
    rng = random.Random(seed * 100_003 + batch_number)
    start = datetime(2026, 11, 1, 8, 0, 0) + timedelta(days=batch_number % 28)
    entries: list[dict[str, str]] = []
    balance = Decimal("0")

    def base_row(journal_type: str, when: datetime) -> dict[str, str]:
        row = {h: "" for h in HEADER}
        row.update({
            "Company Account": COMPANY,
            "Merchant Account": merchant,
            "Creation Date": when.strftime("%Y-%m-%d %H:%M:%S"),
            "TimeZone": "CET",
            "Type": journal_type,
            "Net Currency": "EUR",
            "Batch Number": str(batch_number),
        })
        return row

    for i in range(rows - 1):
        when = start + timedelta(minutes=7 * i + rng.randint(0, 6))
        roll = rng.random()
        if roll < 0.70:
            journal_type = "Settled"
        elif roll < 0.82:
            journal_type = "Refunded"
        elif roll < 0.88:
            journal_type = "Chargeback"
        else:
            journal_type = "Fee"
        row = base_row(journal_type, when)
        if journal_type == "Fee":
            amount = Decimal(rng.randint(50, 900)) / 100
            row.update({
                "Modification Reference": f"FEE{batch_number}{i:04d}",
                "Net Debit (NC)": _money(amount),
            })
            balance -= amount
            entries.append(row)
            continue
        method, variant = rng.choice(METHODS)
        gross = Decimal(rng.randint(500, 50_000)) / 100
        currency = rng.choice(["EUR", "EUR", "EUR", "USD"])
        rate = Decimal("1") if currency == "EUR" else Decimal("0.92150000")
        net_gross = (gross * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        interchange = (net_gross * Decimal("0.003")).quantize(CENT, rounding=ROUND_HALF_UP)
        scheme = (net_gross * Decimal("0.001")).quantize(CENT, rounding=ROUND_HALF_UP)
        markup = (net_gross * Decimal("0.002")).quantize(CENT, rounding=ROUND_HALF_UP)
        commission = Decimal("0.11")
        costs = interchange + scheme + markup + commission
        row.update({
            "Psp Reference": _psp(rng),
            "Merchant Reference": f"ORDER-{batch_number}-{i:04d}",
            "Payment Method": method,
            "Payment Method Variant": variant,
            "Gross Currency": currency,
            "Exchange Rate": f"{rate:.8f}",
            "Commission (NC)": _money(commission),
            "Markup (NC)": _money(markup),
            "Scheme Fees (NC)": _money(scheme),
            "Interchange (NC)": _money(interchange),
        })
        if journal_type == "Settled":
            net = net_gross - costs
            row.update({"Gross Credit (GC)": _money(gross), "Net Credit (NC)": _money(net)})
            balance += net
        else:
            net = net_gross + costs if journal_type == "Chargeback" else net_gross
            row.update({
                "Modification Reference": _psp(rng),
                "Modification Merchant Reference": f"{journal_type[:3].upper()}-{batch_number}-{i:04d}",
                "Gross Debit (GC)": _money(gross),
                "Net Debit (NC)": _money(net),
            })
            balance -= net
        entries.append(row)

    payout = base_row("MerchantPayout", start + timedelta(hours=23))
    payout.update({"Modification Reference": f"PAYOUT{batch_number:06d}"})
    if balance >= 0:
        payout["Net Debit (NC)"] = _money(balance)
    else:
        payout["Net Credit (NC)"] = _money(-balance)
    entries.append(payout)
    return entries


def write_csv(path: Path, rows: list[dict[str, str]], header: list[str] | None = None) -> Path:
    header = header or HEADER
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=header, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return path


def file_name(batch_number: int, suffix: str = "") -> str:
    return f"settlement_detail_report_batch_{batch_number}{suffix}.csv"


def write_fixtures(out_dir: str | Path, seed: int = 7, rows: int = 40) -> dict[str, Path]:
    """The four fixtures: clean, re-sent, extra column and bad data."""
    out = Path(out_dir)
    clean_rows = generate_batch(101, rows, seed)
    clean = write_csv(out / file_name(101), clean_rows)

    resent_rows = list(clean_rows)
    random.Random(seed).shuffle(resent_rows)
    resent = write_csv(out / file_name(101, "_resent"), resent_rows)

    extra_rows = generate_batch(102, rows, seed)
    for i, row in enumerate(extra_rows):
        row[EXTRA_COLUMN] = f"ACQ{102:04d}{i:05d}"
    extra = write_csv(out / file_name(102), extra_rows, HEADER + [EXTRA_COLUMN])

    bad_rows = generate_batch(103, rows, seed)
    bad_rows[1]["Gross Currency"] = "EURO"
    bad_rows[2]["Batch Number"] = ""
    bad = write_csv(out / file_name(103), bad_rows)

    return {"clean": clean, "resent": resent, "extra_column": extra, "bad_data": bad}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Write synthetic Adyen settlement detail fixtures")
    parser.add_argument("--out", default="data/synthetic/out")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--rows", type=int, default=40)
    args = parser.parse_args(argv)
    for name, path in write_fixtures(args.out, args.seed, args.rows).items():
        print(f"{name:13} {path}")


if __name__ == "__main__":
    main()
