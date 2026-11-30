import csv
from decimal import Decimal

from data.synthetic.generate import EXTRA_COLUMN, HEADER, generate_batch, write_fixtures


def _d(v):
    return Decimal(v) if v else Decimal("0")


def test_generator_is_seeded():
    assert generate_batch(5, seed=1) == generate_batch(5, seed=1)
    assert generate_batch(5, seed=1) != generate_batch(5, seed=2)


def test_batch_has_one_balancing_payout():
    rows = generate_batch(9, rows=60)
    payouts = [r for r in rows if r["Type"] == "MerchantPayout"]
    assert len(payouts) == 1
    entries = sum(_d(r["Net Credit (NC)"]) - _d(r["Net Debit (NC)"]) for r in rows if r["Type"] != "MerchantPayout")
    assert entries == _d(payouts[0]["Net Debit (NC)"]) - _d(payouts[0]["Net Credit (NC)"])
    assert {r["Type"] for r in rows} >= {"Settled", "Fee", "MerchantPayout"}
    assert all(not r["Psp Reference"] for r in rows if r["Type"] in ("Fee", "MerchantPayout"))


def test_four_fixtures(tmp_path):
    files = write_fixtures(tmp_path)
    assert set(files) == {"clean", "resent", "extra_column", "bad_data"}
    read = {k: list(csv.reader(p.open(encoding="utf-8"))) for k, p in files.items()}
    assert read["clean"][0] == HEADER
    assert read["extra_column"][0] == HEADER + [EXTRA_COLUMN]
    assert sorted(read["clean"][1:]) == sorted(read["resent"][1:])
    assert read["clean"][1:] != read["resent"][1:]
    bad = read["bad_data"]
    assert any(r[HEADER.index("Gross Currency")] == "EURO" for r in bad[1:])
    assert any(r[HEADER.index("Batch Number")] == "" for r in bad[1:])
