from datetime import date, datetime, timezone

import pytest

from data.synthetic.generate import write_fixtures
from prism.connectors.file_csv import compare_header, land_file, read_file, record_hash

NOW = datetime(2026, 11, 30, tzinfo=timezone.utc)


def test_compare_header_detects_added_and_missing(spec):
    header = [c.source for c in spec.columns]
    assert not compare_header(spec, header).breaking
    change = compare_header(spec, header[1:] + ["New Col"])
    assert change.added == ["New Col"] and change.missing == ["Company Account"]
    assert compare_header(spec, list(reversed(header))).reordered


def test_land_file_keeps_file_under_load_date(settings, spec, tmp_path):
    files = write_fixtures(tmp_path / "fx")
    landed = land_file(settings, spec, files["clean"], date(2026, 11, 30))
    assert landed.parent.name == "load_date=2026-11-30"
    assert landed.read_bytes() == files["clean"].read_bytes()
    assert "finance_accounting" in landed.parts


def test_land_file_rejects_other_names(settings, spec, tmp_path):
    other = tmp_path / "something_else.csv"
    other.write_text("a\n1\n")
    with pytest.raises(ValueError, match="file pattern"):
        land_file(settings, spec, other)


def test_read_adds_landing_columns(settings, spec, tmp_path):
    files = write_fixtures(tmp_path)
    read = read_file(settings, spec, files["clean"], "b1", NOW)
    assert len(read.rows) == 40
    row = read.rows[0]
    for col in ("batch_id", "load_timestamp", "record_hash", "op_type", "schema_version", "source_file"):
        assert col in row
    assert row["batch_id"] == "b1" and row["op_type"] == "I" and row["source_file"] == files["clean"].name


def test_landing_column_names_come_from_config(settings, spec, tmp_path):
    settings.landing_columns["batch_id"] = "load_batch"
    read = read_file(settings, spec, write_fixtures(tmp_path)["clean"], "b1", NOW)
    assert read.rows[0]["load_batch"] == "b1" and "batch_id" not in read.rows[0]


def test_record_hash_is_stable_across_resend(settings, spec, tmp_path):
    files = write_fixtures(tmp_path)
    a = {r["record_hash"] for r in read_file(settings, spec, files["clean"], "a", NOW).rows}
    b = {r["record_hash"] for r in read_file(settings, spec, files["resent"], "b", NOW).rows}
    assert a == b and len(a) == 40
    assert record_hash(["x", ""]) == record_hash(["x", None])


def test_extra_column_flagged(settings, spec, tmp_path):
    read = read_file(settings, spec, write_fixtures(tmp_path)["extra_column"], "b", NOW)
    assert read.schema_change.added == ["Acquirer Reference"]
