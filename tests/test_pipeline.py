import csv
from datetime import date

from data.synthetic.generate import HEADER, write_fixtures
from prism.connectors.file_csv import land_file
from prism.core.ledger import Ledger
from prism.core.pipeline import SCHEMA_CHANGE, SKIPPED, SUCCEEDED, TESTS_FAILED, run_file
from prism.engine.local_iceberg import LocalIcebergEngine

DAY = date(2026, 11, 30)


def _run(settings, spec, engine, path, **kw):
    return run_file(settings, spec, land_file(settings, spec, path, DAY), engine, **kw)


def test_end_to_end_reconciles(settings, spec, tmp_path):
    files = write_fixtures(tmp_path / "fx")
    engine = LocalIcebergEngine(settings)

    clean = _run(settings, spec, engine, files["clean"])
    assert clean.status == SUCCEEDED, clean.message
    assert clean.rows["base_inserted"] == 40 and all(c.passed for c in clean.checks)

    resent = _run(settings, spec, engine, files["resent"])
    assert resent.status == SUCCEEDED
    assert resent.rows["base_skipped"] == 40 and resent.rows["base_inserted"] == 0

    extra = _run(settings, spec, engine, files["extra_column"])
    assert extra.status == SCHEMA_CHANGE and extra.schema_change["added"] == ["Acquirer Reference"]

    bad = _run(settings, spec, engine, files["bad_data"])
    assert bad.status == TESTS_FAILED

    assert engine.count(spec, "base") == 40
    assert engine.count(spec, "datalake") == 40  # SCD2 datalake: the resent file adds no versions
    base = engine.read_table(spec, "base")
    assert {"created_ts", "updated_ts", "key_hash"} <= set(base[0])
    events = (settings.warehouse / "_prism" / "schema_events.jsonl").read_text()
    assert "Acquirer Reference" in events
    assert len(Ledger(settings.warehouse).runs()) == 4


def test_same_file_twice_is_skipped(settings, spec, tmp_path):
    files = write_fixtures(tmp_path / "fx")
    engine = LocalIcebergEngine(settings)
    assert _run(settings, spec, engine, files["clean"]).status == SUCCEEDED
    assert _run(settings, spec, engine, files["clean"]).status == SKIPPED
    forced = _run(settings, spec, engine, files["clean"], force=True)
    assert forced.status == SUCCEEDED and forced.rows["base_skipped"] == 40


def test_changed_row_updates_base_and_keeps_created_ts(settings, spec, tmp_path):
    files = write_fixtures(tmp_path / "fx")
    engine = LocalIcebergEngine(settings)
    _run(settings, spec, engine, files["clean"])
    before = {r["merchant_reference"]: r for r in engine.read_table(spec, "base")}

    rows = list(csv.DictReader(files["clean"].open(encoding="utf-8")))
    target = next(r for r in rows if r["Type"] == "Settled")
    target["Payment Method Variant"] = "changed"
    changed = tmp_path / "settlement_detail_report_batch_101_v2.csv"
    with changed.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=HEADER, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)

    result = _run(settings, spec, engine, changed)
    assert result.status == SUCCEEDED
    assert (result.rows["base_updated"], result.rows["base_skipped"]) == (1, 39)
    after = {r["merchant_reference"]: r for r in engine.read_table(spec, "base")}
    row = after[target["Merchant Reference"]]
    assert row["payment_method_variant"] == "changed"
    assert row["created_ts"] == before[target["Merchant Reference"]]["created_ts"]
    assert len(engine.read_table(spec, "base")) == 40
    assert (result.rows["datalake"], result.rows["datalake_updated"], result.rows["datalake_skipped"]) == (40, 1, 39)
    lake = engine.read_table(spec, "datalake")
    versions = [r for r in lake if r["merchant_reference"] == target["Merchant Reference"]
                and r["psp_reference"] == target["Psp Reference"]]
    assert len(lake) == 41 and sorted(r["latest_row_indicator"] for r in versions) == ["N", "Y"]
