"""AWS DMS change files (D98): full load and change files, no header row, Op column, CSV and Parquet."""

import csv
import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from data.synthetic import dms_cdc
from prism.connectors.file_csv import read_file
from prism.connectors.file_csv.connector import hashed_columns, run_order
from prism.core import catalog, job_bundle, onboard, source_types
from prism.core.spec import ObjectSpec
from tests.test_domain_publish import link

D = "finance_accounting"
NOW = datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)


def _spec(settings, **source):
    spec = catalog.load_object(settings, D, "bank_transfer")
    if not source:
        return spec
    data = spec.model_dump(mode="json")
    data["source"].update(source)
    return ObjectSpec.model_validate(data)


def _versions(rows, transfer_id):
    return sorted((r for r in rows if r["transfer_id"] == transfer_id), key=lambda r: r["record_effective_date"])


# The synthetic files ----------------------------------------------------------------------------------------

def test_dms_files_follow_the_s3_target_layout(tmp_path):
    paths = dms_cdc.write_files(tmp_path)
    assert {p.name for p in paths.values()} == {"LOAD00000001.csv", "20261130-080512345.csv"}
    full = list(csv.reader(paths["full_load"].open(encoding="utf-8")))
    changes = list(csv.reader(paths["changes"].open(encoding="utf-8")))
    # No header row; full-load rows have no Op and an empty transact_seq; change rows start with Op
    assert len(full) == 6 and full[0][1] == "1" and len(full[0]) == len(dms_cdc.COLUMNS) + 2 and full[0][-1] == ""
    assert [r[0] for r in changes] == ["U", "U", "U", "U", "D", "I", "I", "U"]
    seqs = [r[-1] for r in changes]
    assert seqs == sorted(seqs) and all(len(s) == 35 for s in seqs)


def test_dms_parquet_files_carry_column_names(tmp_path):
    import pyarrow.parquet as pq

    paths = dms_cdc.write_files(tmp_path, "parquet")
    assert pq.read_table(paths["changes"]).column_names[:2] == ["Op", "dms_commit_ts"]
    assert "Op" not in pq.read_table(paths["full_load"]).column_names


# Reading ----------------------------------------------------------------------------------------------------

def test_seeded_dms_object_and_spec_fields(settings):
    spec = _spec(settings)
    src = spec.source
    assert (src.csv_header, src.full_load_pattern, src.file_format) == (False, "LOAD*", "csv")
    assert src.is_full_load("LOAD0000000A.csv") and not src.is_full_load("20261130-080512345.csv")
    assert catalog.cdc_tool(settings, spec) == "aws_dms"
    assert catalog.cdc_tool(settings, catalog.load_object(settings, D, "payment_in_transit")) == "qlik"
    # Operation, sequence and commit time are not business values, so they stay out of the record hash
    assert not {"op", "transact_seq", "dms_commit_ts"} & hashed_columns(spec)


def test_full_load_without_op_reads_as_inserts(settings, tmp_path):
    spec = _spec(settings)
    read = read_file(settings, spec, dms_cdc.write_files(tmp_path)["full_load"], "b1", NOW)
    assert not read.schema_change.breaking, read.schema_change.summary()
    assert len(read.rows) == 6
    assert {r["op"] for r in read.rows} == {"I"} and {r["op_type"] for r in read.rows} == {"I"}
    assert read.rows[0]["transfer_id"] == "1" and read.rows[0]["transact_seq"] == ""


def test_change_file_maps_columns_by_position(settings, tmp_path):
    spec = _spec(settings)
    read = read_file(settings, spec, dms_cdc.write_files(tmp_path)["changes"], "b2", NOW)
    assert not read.schema_change.breaking
    assert [r["op_type"] for r in read.rows] == ["U", "U", "U", "U", "D", "I", "I", "U"]
    assert read.rows[3]["transfer_status"] == "executed" and read.rows[3]["dms_commit_ts"].startswith("2026-11-30")


def test_headerless_file_of_the_wrong_width_is_a_schema_change(settings, tmp_path):
    spec = _spec(settings)
    narrow = tmp_path / "20261201-000000000.csv"
    narrow.write_text("U,2026-12-01 00:00:00.000000,1,TRF-1\n", encoding="utf-8")
    assert read_file(settings, spec, narrow, "b", NOW).schema_change.missing[:1] == ["debit_account_id"]
    wide = tmp_path / "20261201-000000001.csv"
    row = dms_cdc.feeds()["changes"][0]
    wide.write_text(",".join([row[c] for c in dms_cdc.layout("changes")] + ["extra"]) + "\n", encoding="utf-8")
    assert read_file(settings, spec, wide, "b", NOW).schema_change.added == ["column_13"]
    # A change file is never short of Op: only full-load files may leave it out
    no_op = tmp_path / "20261201-000000002.csv"
    no_op.write_text(",".join(row[c] for c in dms_cdc.layout("full_load")) + "\n", encoding="utf-8")
    assert read_file(settings, spec, no_op, "b", NOW).schema_change.breaking


def test_full_load_files_run_before_change_files(settings):
    spec = _spec(settings)
    folder = Path("landing/x/load_date=2026-11-30")
    files = [folder / "20261130-080512345.csv", folder / "LOAD00000002.csv", folder / "LOAD00000001.csv",
             Path("landing/x/load_date=2026-11-29/20261129-235959000.csv")]
    assert [p.name for p in run_order(spec, files)] == [
        "20261129-235959000.csv", "LOAD00000001.csv", "LOAD00000002.csv", "20261130-080512345.csv"]


def test_gzip_csv_is_read(settings, tmp_path):
    import gzip

    spec = _spec(settings, file_pattern="*.csv.gz")
    src = dms_cdc.write_files(tmp_path)["changes"]
    packed = tmp_path / "20261130-080512345.csv.gz"
    packed.write_bytes(gzip.compress(src.read_bytes()))
    assert len(read_file(settings, spec, packed, "b", NOW).rows) == 8


def test_full_load_pattern_names_files_only():
    with pytest.raises(ValidationError, match="file names only"):
        ObjectSpec.model_validate({
            "domain": D, "object": "x", "owner": "o",
            "source": {"system": "treasury", "connector": "cdc", "location": "landing/x/", "file_pattern": "*.csv",
                       "op_column": "op", "sequence_column": "s", "full_load_pattern": "full/LOAD*"},
            "columns": [{"name": "op", "source": "op", "type": "string"},
                        {"name": "s", "source": "s", "type": "string"}],
            "key": ["s"]})


# Running ----------------------------------------------------------------------------------------------------

def _run_full_then_changes(settings, spec, full, changes):
    day1 = catalog.run_object(settings, spec, sample=full, business_date=date(2026, 11, 29))[0]
    assert day1["status"] == "succeeded", day1["message"]
    assert day1["rows"]["datalake_inserted"] == 6
    day2 = catalog.run_object(settings, spec, sample=changes, business_date=date(2026, 11, 30))[0]
    assert day2["status"] == "succeeded", day2["message"]
    rows = day2["rows"]
    # 8 change rows: 2 inserts, 5 updates and 1 delete each become a version
    assert (rows["datalake_inserted"], rows["datalake_updated"], rows["datalake_skipped"]) == (2, 6, 0)
    assert rows["datalake_deleted"] == 1
    assert all(c["status"] == "pass" for c in day2["checks"] if c["layer"] == "recon"), day2["checks"]
    with catalog.engine_session(settings) as engine:
        lake = engine.read_table(spec, "datalake")
        base = engine.read_table(spec, "base")
    three = _versions(lake, 3)
    assert [(r["transfer_status"], r["latest_row_indicator"]) for r in three] == [
        ("requested", "N"), ("approved", "N"), ("executed", "Y")]
    # record_effective_date comes from dms_commit_ts; the full-load version closes when the first change starts
    assert three[1]["record_effective_date"] == datetime(2026, 11, 30, 7, 32, tzinfo=timezone.utc)
    assert three[0]["record_expiration_date"] == three[1]["record_effective_date"]
    assert [r["latest_row_indicator"] for r in _versions(lake, 4)] == ["N", "N"]  # deleted: closed + tombstone
    assert sorted(r["transfer_id"] for r in base) == [1, 2, 3, 5, 6, 7, 8]
    assert next(r for r in base if r["transfer_id"] == 8)["amount"] == pytest.approx(4100)
    return day2


def test_dms_full_load_then_changes_into_scd2_datalake(settings):
    spec = _spec(settings)
    assert [o["value"] for o in catalog.run_options(settings, spec)] == ["landed", "dms_full_load", "dms_changes"]
    _run_full_then_changes(settings, spec, "dms_full_load", "dms_changes")
    # Reprocessing the change file adds nothing: every change is at or below the current sequence
    again = catalog.run_object(settings, spec, sample="dms_changes", force=True)[0]
    assert again["status"] == "succeeded", again["message"]
    assert (again["rows"]["datalake_inserted"], again["rows"]["datalake_updated"]) == (0, 0)


def test_dms_parquet_files_run_the_same_way(settings):
    spec = _spec(settings, file_format="parquet", file_pattern="*.parquet", csv_header=None)
    assert [o["value"] for o in catalog.run_options(settings, spec)] == [
        "landed", "dms_full_load_parquet", "dms_changes_parquet"]
    _run_full_then_changes(settings, spec, "dms_full_load_parquet", "dms_changes_parquet")


def test_landed_full_load_and_changes_load_in_order(settings, tmp_path):
    from prism.connectors.file_csv import land_file

    spec = _spec(settings)
    paths = dms_cdc.write_files(tmp_path)
    for p in (paths["changes"], paths["full_load"]):  # both arrive the same day
        land_file(settings, spec, p, date(2026, 11, 30))
    results = catalog.run_object(settings, spec)
    assert [r["file"] for r in results] == ["LOAD00000001.csv", "20261130-080512345.csv"]
    assert all(r["status"] == "succeeded" for r in results), [r["message"] for r in results]


def test_qlik_objects_keep_their_own_samples(settings):
    spec = catalog.load_object(settings, D, "payment_in_transit")
    assert [o["value"] for o in catalog.run_options(settings, spec)] == ["landed", "qlik_initial", "qlik_changes"]


# Onboarding -------------------------------------------------------------------------------------------------

def test_dms_draft_uses_the_dms_layout(settings):
    source_types.add_system(settings, D, "treasury_platform", "cdc", "aws_dms")
    draft = source_types.draft_object(settings, D, "treasury_platform", "account_balance",
                                      {"timestamp_column": "dms_commit_ts"},
                                      columns=["Account Id", "Balance"], key=["Account Id"])
    assert draft["valid"], draft["errors"]
    src = draft["spec"]["source"]
    assert (src["csv_header"], src["full_load_pattern"], src["file_format"]) == (False, "LOAD*", "csv")
    assert src["timestamp_column"] == "dms_commit_ts"
    cols = draft["spec"]["columns"]
    assert [c["source"] for c in cols] == ["Op", "dms_commit_ts", "Account Id", "Balance", "transact_seq"]
    assert cols[-1]["required"] is False  # empty during the full load


def test_dms_parquet_draft_from_an_uploaded_sample(settings, tmp_path):
    source_types.add_system(settings, D, "treasury_platform", "cdc", "aws_dms")
    path = dms_cdc.write_files(tmp_path, "parquet")["changes"]
    sample = onboard.save_sample(settings, path.name, path.read_bytes())
    profile = onboard.profile_sample(settings, sample["id"])
    assert [c["header"] for c in profile["columns"]][:2] == ["Op", "dms_commit_ts"]
    draft = source_types.draft_object(settings, D, "treasury_platform", "transfer_changes",
                                      {"file_format": "parquet"}, sample_id=sample["id"])
    assert draft["valid"], draft["errors"]
    src = draft["spec"]["source"]
    assert src["file_pattern"] == "*.parquet" and "csv_header" not in src
    assert draft["spec"]["columns"][0]["source"] == "Op"


def test_upload_refuses_a_file_that_is_not_parquet(settings):
    with pytest.raises(onboard.SampleError, match="not a Parquet file"):
        onboard.save_sample(settings, "x.parquet", b"not parquet")


# Publish ----------------------------------------------------------------------------------------------------

def test_publish_carries_the_dms_reader_settings(settings):
    link(settings, {"repo": "example-org/finance-accounting-aws", "lumen_version": "0.3.1"})
    spec = _spec(settings)
    repo = catalog.load_domain(settings, D).repository_for("treasury")
    bundle = job_bundle.render(settings, spec, repo)
    published = yaml.safe_load(next(f.content for f in bundle.files if f.kind == "spec"))
    assert {k: published["source"][k] for k in ("csv_header", "full_load_pattern", "file_format")} == {
        "csv_header": False, "full_load_pattern": "LOAD*", "file_format": "csv"}
    job = json.loads(next(f.content for f in bundle.files if f.kind == "job"))
    assert job["connector"] == "cdc" and job["object_key"] == "finance_accounting.treasury.bank_transfer"
