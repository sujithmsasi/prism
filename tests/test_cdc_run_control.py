"""Qlik CDC apply, etl_business_date, effective-date mapping and configurable SCD2 columns (D58 to D61)."""

import csv
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from data.synthetic import qlik_cdc
from prism.api.app import create_app
from prism.connectors.file_csv import record_hash
from prism.connectors.file_csv.connector import hashed_columns, op_codes
from prism.core import catalog
from prism.core.config import DEFAULT_SCD2_OPEN_END, load_settings
from prism.engine.local_iceberg import LocalIcebergEngine
from tests.conftest import payment_term_spec

D = "finance_accounting"
OPEN_END = datetime.fromisoformat(DEFAULT_SCD2_OPEN_END)


def _datalake(settings, spec):
    with catalog.engine_session(settings) as engine:
        return engine.read_table(spec, "datalake")


def _versions(rows, payment_id):
    return sorted((r for r in rows if r["payment_id"] == payment_id), key=lambda r: r["header__change_seq"])


# Qlik change files ------------------------------------------------------------------------------

def test_qlik_files_follow_the_change_table_layout(tmp_path):
    paths = qlik_cdc.write_files(tmp_path)
    header = paths["changes"].read_text(encoding="utf-8").splitlines()[0].split(",")
    assert header[:7] == ["header__change_seq", "header__change_oper", "header__change_mask",
                          "header__stream_position", "header__operation", "header__transaction_id", "header__timestamp"]
    rows = qlik_cdc.feeds()["changes"]
    images = [r for r in rows if r["header__operation"] == "BEFOREIMAGE"]
    assert images and all(r["header__change_oper"] == "B" for r in images)
    # A before-image carries the change number of its update, and sequences only increase
    seqs = [r["header__change_seq"] for r in rows if r["header__operation"] != "BEFOREIMAGE"]
    assert seqs == sorted(seqs) and all(len(s) == 35 for s in seqs)
    assert {r["header__change_seq"] for r in images} <= set(seqs)


def test_cdc_op_codes_and_hash_leave_out_header_columns(settings):
    spec = catalog.load_object(settings, D, "payment_in_transit")
    assert op_codes(spec) == {"INSERT": "I", "UPDATE": "U", "DELETE": "D", "BEFOREIMAGE": "B"}
    hashed = hashed_columns(spec)
    assert "payment_id" in hashed and not any(c.startswith("header__") for c in hashed)
    assert hashed_columns(catalog.load_object(settings, D, "paninfo")) == {
        c.name for c in catalog.load_object(settings, D, "paninfo").columns}
    assert record_hash(["a", "b"]) != record_hash(["a", "c"])


def test_qlik_cdc_applies_inserts_updates_and_deletes_in_sequence(settings):
    spec = catalog.load_object(settings, D, "payment_in_transit")
    options = [o["value"] for o in catalog.run_options(settings, spec)]
    assert options == ["landed", "qlik_initial", "qlik_changes"]

    day1 = catalog.run_object(settings, spec, sample="qlik_initial", business_date=date(2026, 11, 29))[0]
    assert day1["status"] == "succeeded", day1["message"]
    assert day1["rows"]["datalake_inserted"] == 8 and day1["etl_business_date"] == "2026-11-29"

    day2 = catalog.run_object(settings, spec, sample="qlik_changes", business_date=date(2026, 11, 30))[0]
    assert day2["status"] == "succeeded", day2["message"]
    rows = day2["rows"]
    # 13 change rows: 2 inserts, 5 updates and 1 delete become versions; 5 before-images are skipped
    assert (rows["datalake_inserted"], rows["datalake_updated"], rows["datalake_skipped"]) == (2, 6, 5)
    assert rows["datalake_deleted"] == 1
    assert all(c["status"] == "pass" for c in day2["checks"] if c["layer"] == "recon"), day2["checks"]

    lake = _datalake(settings, spec)
    three = _versions(lake, 3)
    assert [(r["transit_status"], r["latest_row_indicator"]) for r in three] == [
        ("initiated", "N"), ("in_transit", "N"), ("settled", "Y")]
    # record_effective_date comes from header__timestamp; each version closes when the next one starts
    assert three[1]["record_effective_date"] == datetime(2026, 11, 30, 7, 32, tzinfo=timezone.utc)
    assert three[0]["record_expiration_date"] == three[1]["record_effective_date"]
    assert three[1]["record_expiration_date"] == three[2]["record_effective_date"]
    assert three[2]["record_expiration_date"] == OPEN_END

    four = _versions(lake, 4)
    assert [(r["op_type"], r["latest_row_indicator"]) for r in four] == [("I", "N"), ("D", "N")]
    assert four[1]["record_effective_date"] == four[1]["record_expiration_date"] == four[0]["record_expiration_date"]

    current = [r for r in lake if r["latest_row_indicator"] == "Y"]
    assert sorted(r["payment_id"] for r in current) == [1, 2, 3, 5, 6, 7, 8, 9, 10]
    assert next(r for r in current if r["payment_id"] == 10)["amount"] == pytest.approx(2400)
    assert {r["etl_business_date"] for r in lake if r["header__change_seq"].startswith("20261130")} == {date(2026, 11, 30)}

    with catalog.engine_session(settings) as engine:
        base = {r["payment_id"]: r for r in engine.read_table(spec, "base")}
    assert sorted(base) == [1, 2, 3, 5, 6, 7, 8, 9, 10] and base[3]["transit_status"] == "settled"


def test_reprocessing_a_cdc_file_adds_nothing(settings):
    spec = catalog.load_object(settings, D, "payment_in_transit")
    catalog.run_object(settings, spec, sample="qlik_initial")
    catalog.run_object(settings, spec, sample="qlik_changes")
    before = len(_datalake(settings, spec))
    again = catalog.run_object(settings, spec, sample="qlik_changes", force=True)[0]
    assert again["status"] == "succeeded", again["message"]
    assert (again["rows"]["datalake_inserted"], again["rows"]["datalake_updated"]) == (0, 0)
    assert len(_datalake(settings, spec)) == before


def _state(settings, spec):
    """What a load must leave alone: the datalake versions, and the current rows of the datalake and base."""
    with catalog.engine_session(settings) as engine:
        lake, base = engine.read_table(spec, "datalake"), engine.read_table(spec, "base")
    return (len(lake), sorted((r["payment_id"], r["transit_status"]) for r in lake if r["latest_row_indicator"] == "Y"),
            sorted((r["payment_id"], r["transit_status"]) for r in base))


def test_an_older_change_file_loaded_again_changes_nothing(settings):
    """Payment 4 is deleted and payment 3 is settled by the second file. The first file knows neither."""
    spec = catalog.load_object(settings, D, "payment_in_transit")
    catalog.run_object(settings, spec, sample="qlik_initial")
    catalog.run_object(settings, spec, sample="qlik_changes")
    before = _state(settings, spec)
    assert 4 not in dict(before[1]) and 4 not in dict(before[2]) and dict(before[2])[3] == "settled"
    again = catalog.run_object(settings, spec, sample="qlik_initial", force=True)[0]
    assert again["status"] == "succeeded", again["message"]
    assert again["rows"]["datalake_inserted"] == again["rows"]["datalake_updated"] == 0 < again["rows"]["datalake_skipped"]
    assert _state(settings, spec) == before


def _feed(settings, spec, tmp_path, name, changes):
    """Load a change file made of (operation, sequence, status) for payment 4, after the first Qlik file."""
    from prism.core.pipeline import run_file

    row = next(r for r in qlik_cdc.feeds()["initial"] if str(r["payment_id"]) == "4")
    path = tmp_path / f"payment_in_transit__ct_{name}.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(row))
        writer.writeheader()
        writer.writerows({**row, "header__change_oper": o, "header__change_seq": seq + "9" * 19, "transit_status": status,
                          "header__operation": {"I": "INSERT", "U": "UPDATE", "D": "DELETE"}[o],
                          "header__timestamp": f"2026-12-01 {seq[8:10]}:{seq[10:12]}:00.000000"} for o, seq, status in changes)
    with catalog.engine_session(settings) as engine:
        result = run_file(settings, spec, path, engine)
    assert result.status == "succeeded", result.message
    return result.rows


def test_a_late_change_from_before_the_delete_is_skipped(settings, tmp_path):
    spec = catalog.load_object(settings, D, "payment_in_transit")
    catalog.run_object(settings, spec, sample="qlik_initial")
    _feed(settings, spec, tmp_path, "20261201T100000", [("D", "2026120110000000", "initiated")])
    before = _state(settings, spec)
    late = _feed(settings, spec, tmp_path, "20261201T110000", [("U", "2026120109000000", "in_transit")])
    assert (late["datalake_inserted"], late["datalake_updated"], late["datalake_skipped"]) == (0, 0, 1)
    assert _state(settings, spec) == before


def test_a_key_made_again_after_its_delete_is_current(settings, tmp_path):
    """Also when the same file still has a late change from before the delete."""
    spec = catalog.load_object(settings, D, "payment_in_transit")
    catalog.run_object(settings, spec, sample="qlik_initial")
    _feed(settings, spec, tmp_path, "20261201T100000", [("D", "2026120110000000", "initiated")])
    rows = _feed(settings, spec, tmp_path, "20261201T120000",
                 [("U", "2026120109000000", "in_transit"), ("I", "2026120112000000", "settled")])
    assert (rows["datalake_inserted"], rows["datalake_updated"], rows["datalake_skipped"]) == (1, 0, 1)
    _, lake, base = _state(settings, spec)
    assert dict(lake)[4] == dict(base)[4] == "settled"


def test_update_that_changes_no_business_value_adds_no_version(settings, tmp_path):
    spec = catalog.load_object(settings, D, "payment_in_transit")
    catalog.run_object(settings, spec, sample="qlik_initial")
    rows = qlik_cdc.feeds()["initial"][:1]
    noop = {**rows[0], "header__change_seq": "2026113009000000" + "9" * 19, "header__change_oper": "U",
            "header__operation": "UPDATE", "header__timestamp": "2026-11-30 09:00:00.000000"}
    path = tmp_path / "payment_in_transit__ct_20261130T090000.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(noop))
        writer.writeheader()
        writer.writerow(noop)
    with catalog.engine_session(settings) as engine:
        from prism.core.pipeline import run_file

        result = run_file(settings, spec, path, engine)
    assert result.status == "succeeded", result.message
    assert (result.rows["datalake_inserted"], result.rows["datalake_updated"], result.rows["datalake_skipped"]) == (0, 0, 1)


# Effective date mapping -------------------------------------------------------------------------

def test_effective_date_options_validate():
    with pytest.raises(ValidationError, match="effective_date_column"):
        payment_term_spec(datalake={"effective_date": "column"})
    with pytest.raises(ValidationError, match="date or timestamp"):
        payment_term_spec(datalake={"effective_date": "column", "effective_date_column": "term_code"})
    with pytest.raises(ValidationError, match="effective_date_pattern"):
        payment_term_spec(datalake={"effective_date": "file_name"})
    with pytest.raises(ValidationError, match="one group"):
        payment_term_spec(datalake={"effective_date": "file_name", "effective_date_pattern": r"\d{8}"})


def test_effective_date_from_arrival_business_date_column_or_file_name(settings):
    now = datetime(2026, 11, 30, 6, 0, tzinfo=timezone.utc)
    row = {"updated_at": datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc), "etl_business_date": date(2026, 11, 29),
           "source_file": "payment_term_20261127.csv"}
    engine = LocalIcebergEngine(settings)
    try:
        assert engine.effective_time(payment_term_spec(), row, now) == now
        assert engine.effective_time(payment_term_spec(datalake={"effective_date": "business_date"}), row, now) == \
            datetime(2026, 11, 29, tzinfo=timezone.utc)
        by_col = payment_term_spec(datalake={"effective_date": "column", "effective_date_column": "updated_at"})
        assert engine.effective_time(by_col, row, now) == row["updated_at"]
        by_name = payment_term_spec(datalake={"effective_date": "file_name", "effective_date_pattern": r"_(\d{8})\.csv$"})
        assert engine.effective_time(by_name, row, now) == datetime(2026, 11, 27, tzinfo=timezone.utc)
        with pytest.raises(ValueError, match="does not match"):
            engine.effective_time(by_name, {**row, "source_file": "other.csv"}, now)
    finally:
        engine.close()


# SCD2 column names from config ------------------------------------------------------------------

def test_scd2_names_and_flags_come_from_config(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("scd2:\n  columns: {is_current: current_flag}\n  flags: {current: '1', expired: '0'}\n"
                   "  open_end: null\nlanding_columns: {etl_business_date: business_dt}\n", encoding="utf-8")
    s = load_settings(tmp_path, cfg)
    assert s.scd2("is_current") == "current_flag" and s.scd2("effective_from") == "record_effective_date"
    assert s.scd2_flags == {"current": "1", "expired": "0"} and s.scd2_open_end is None
    assert s.col("etl_business_date") == "business_dt"
    defaults = load_settings(tmp_path, tmp_path / "missing.yaml")
    assert defaults.scd2_open_end == OPEN_END and defaults.scd2_flags["current"] == "Y"


def test_tables_with_the_earlier_scd2_names_are_renamed_once(settings):
    """A local warehouse written with effective_from, effective_to and is_current keeps its history."""
    from dataclasses import replace

    legacy = replace(settings, scd2_columns={"effective_from": "effective_from", "effective_to": "effective_to",
                                             "is_current": "is_current"}, scd2_flags={"current": "Y", "expired": "N"},
                     scd2_open_end=None)
    spec = payment_term_spec(load_mode="incremental_file")
    c = settings.col
    t0, t1 = datetime(2026, 11, 1, tzinfo=timezone.utc), datetime(2026, 11, 2, tzinfo=timezone.utc)

    def rows(code, at):
        return [{"payment_term_id": 1, "term_code": code, "days_due": 30, "updated_at": at, c("batch_id"): "b",
                 c("load_timestamp"): at, c("record_hash"): code, c("op_type"): "I", c("schema_version"): 1,
                 c("source_file"): "f.csv"}]

    old = LocalIcebergEngine(legacy)
    try:
        old.merge_datalake(spec, rows("A", t0), t0)
        old.merge_datalake(spec, rows("A2", t1), t1)
        tbl = old.table(spec, "datalake")
        # what the earlier engine wrote: booleans in is_current
        data = tbl.scan().to_arrow()
        import pyarrow as pa
        flags = pa.array([v == "Y" for v in data.column("is_current").to_pylist()])
        old.catalog.drop_table(f"datalake.{spec.table_name}")
        fields = [f if f.name != "is_current" else pa.field("is_current", pa.bool_()) for f in data.schema]
        boolean = pa.Table.from_arrays([flags if n == "is_current" else data.column(n) for n in data.schema.names],
                                       schema=pa.schema(fields))
        new_tbl = old.catalog.create_table(f"datalake.{spec.table_name}", schema=boolean.schema)
        new_tbl.append(boolean)
    finally:
        old.close()

    engine = LocalIcebergEngine(settings)
    try:
        lake = sorted(engine.read_table(spec, "datalake"), key=lambda r: r["record_effective_date"])
        assert "is_current" not in lake[0]
        assert [(r["term_code"], r["latest_row_indicator"]) for r in lake] == [("A", "N"), ("A2", "Y")]
        assert lake[0]["record_expiration_date"] == t1 and lake[1]["record_expiration_date"] == OPEN_END
    finally:
        engine.close()


# Business date through the API ------------------------------------------------------------------

def test_api_run_takes_a_business_date(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    r = client.post(f"/api/objects/{D}/payment_in_transit/runs",
                    json={"sample": "qlik_initial", "business_date": "2026-11-15"})
    assert r.status_code == 200, r.text
    run = r.json()["results"][0]
    assert run["status"] == "succeeded" and run["etl_business_date"] == "2026-11-15"
    assert client.post(f"/api/objects/{D}/payment_in_transit/runs", json={"business_date": "nope"}).status_code == 422
