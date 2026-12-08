"""Generated key tests on CDC objects (D109): a change is the key plus its place in the change order on staging,
and the key is unique among current rows in the datalake after the changes apply."""

import csv
from datetime import date

from data.synthetic import catalog_seed, qlik_cdc
from prism.core import catalog
from prism.core.ai_draft import check_against_sample
from prism.core.checks import current_key_unique, staging_checks
from prism.core.pipeline import run_file
from prism.core.staging import key_hash
from prism.core.spec import ObjectSpec

D = "finance_accounting"


def _by_name(results):
    return {(r.layer, r.name): r for r in results}


def _qlik(settings):
    return catalog.load_object(settings, D, "payment_in_transit")


def _rows(spec, *changes):
    """Typed staging rows for payment_id 1: (sequence, op_type, record_hash)."""
    return [{"payment_id": 1, "header__change_seq": seq, "op_type": op, "record_hash": rh,
             "header__timestamp": None} for seq, op, rh in changes]


def test_seeded_cdc_objects_carry_key_unique(settings):
    for obj in ("payment_in_transit", "bank_transfer"):
        spec = catalog.load_object(settings, D, obj)
        assert spec.source.connector == "cdc" and "key_unique" in spec.tests.generated
    # The seed file and the committed YAML agree (generated specs are never hand-edited)
    built = catalog_seed.build()
    for path, text in built.items():
        if path.stem in ("payment_in_transit", "bank_transfer"):
            assert path.read_text(encoding="utf-8") == text


def test_several_changes_to_one_key_pass_on_staging(settings):
    spec = _qlik(settings)
    rows = _rows(spec, ("001", "I", "a"), ("002", "B", "a"), ("002", "U", "b"), ("003", "U", "c"))
    result = _by_name(staging_checks(spec, rows, []))[("staging", "key_unique")]
    assert result.passed, result.detail


def test_two_different_changes_at_one_sequence_fail(settings):
    spec = _qlik(settings)
    rows = _rows(spec, ("001", "I", "a"), ("002", "U", "b"), ("002", "U", "c"))
    result = _by_name(staging_checks(spec, rows, []))[("staging", "key_unique")]
    assert not result.passed
    assert result.detail.startswith("1 changes")
    assert result.samples == [f"{key_hash(spec, rows[0])[:12]} at header__change_seq=002"]


def test_an_exact_repeat_of_a_change_is_not_a_duplicate(settings):
    spec = _qlik(settings)
    rows = _rows(spec, ("001", "I", "a"), ("001", "I", "a"))
    assert _by_name(staging_checks(spec, rows, []))[("staging", "key_unique")].passed


def test_landing_column_names_come_from_the_caller(settings):
    spec = _qlik(settings)
    rows = [{"payment_id": 1, "header__change_seq": "002", "chg": op, "rhash": "x"} for op in ("B", "U")]
    rows[0]["rhash"] = "before"
    found = staging_checks(spec, rows, [], record_hash_col="rhash", op_type_col="chg")
    assert _by_name(found)[("staging", "key_unique")].passed


def test_blank_sequence_falls_back_to_the_change_time(settings):
    """A DMS full load has no transact_seq: two rows for one key with the same read time are duplicates."""
    spec = catalog.load_object(settings, D, "bank_transfer")
    row = {"transfer_id": 1, "transact_seq": None, "dms_commit_ts": "t1", "op_type": "I"}
    same = [{**row, "record_hash": "a"}, {**row, "record_hash": "b"}]
    assert not _by_name(staging_checks(spec, same, []))[("staging", "key_unique")].passed
    later = [{**row, "record_hash": "a"}, {**row, "dms_commit_ts": "t2", "op": "U", "record_hash": "b"}]
    assert _by_name(staging_checks(spec, later, []))[("staging", "key_unique")].passed


def test_non_cdc_objects_keep_the_plain_key_test(spec):
    rows = [{"merchant_account": "M", "batch_number": 1, "psp_reference": "p", "journal_type": "Fee",
             "record_hash": h} for h in ("a", "b")]
    raw = [{c: r.get(c) for c in ["merchant_account", "batch_number", "psp_reference", "journal_type",
                                  "record_hash"]} for r in rows]
    result = _by_name(staging_checks(spec, raw, []))[("staging", "key_unique")]
    assert not result.passed and result.detail == "1 keys with more than one distinct row"


def test_current_key_unique_result():
    ok = current_key_unique([], "datalake", "latest_row_indicator")
    assert ok.passed and ok.layer == "datalake" and ok.name == "key_unique"
    bad = current_key_unique(["abcdef0123456789"], "datalake", "latest_row_indicator")
    assert not bad.passed and bad.samples == ["abcdef012345"]
    assert "latest_row_indicator" in bad.detail


def test_qlik_changes_load_with_key_unique_on_staging_and_datalake(settings):
    spec = _qlik(settings)
    day1 = catalog.run_object(settings, spec, sample="qlik_initial", business_date=date(2026, 11, 29))[0]
    assert day1["status"] == "succeeded", day1["message"]
    day2 = catalog.run_object(settings, spec, sample="qlik_changes", business_date=date(2026, 11, 30))[0]
    assert day2["status"] == "succeeded", day2["message"]
    checks = {(c["layer"], c["name"]): c for c in day2["checks"]}
    assert checks[("staging", "key_unique")]["status"] == "pass"
    assert checks[("datalake", "key_unique")]["status"] == "pass"
    assert checks[("base", "key_unique")]["status"] == "pass"


def test_dms_full_load_and_changes_pass_key_unique(settings):
    spec = catalog.load_object(settings, D, "bank_transfer")
    for sample in ("dms_full_load", "dms_changes"):
        run = catalog.run_object(settings, spec, sample=sample)[0]
        assert run["status"] == "succeeded", run["message"]
        checks = {(c["layer"], c["name"]): c["status"] for c in run["checks"]}
        assert checks[("staging", "key_unique")] == checks[("datalake", "key_unique")] == "pass"


def test_two_current_rows_for_a_key_stop_the_run_before_base(settings, tmp_path, monkeypatch):
    spec = _qlik(settings)
    catalog.run_object(settings, spec, sample="qlik_initial")
    row = {**qlik_cdc.feeds()["initial"][0], "header__change_seq": "2026113009000000" + "9" * 19,
           "header__change_oper": "U", "header__operation": "UPDATE", "amount": "1.00",
           "header__timestamp": "2026-11-30 09:00:00.000000"}
    path = tmp_path / "payment_in_transit__ct_20261130T090000.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    with catalog.engine_session(settings) as engine:
        monkeypatch.setattr(type(engine), "duplicate_current_keys", lambda self, s, layer: ["f" * 64])
        base_before = len(engine.read_table(spec, "base"))
        result = run_file(settings, spec, path, engine)
        assert result.status == "failed"
        assert "datalake tests failed" in result.message
        assert len(engine.read_table(spec, "base")) == base_before
    datalake = [c for c in result.checks if c.layer == "datalake" and c.name == "key_unique"]
    assert datalake and not datalake[0].passed


def test_local_engine_finds_keys_with_two_current_rows(settings):
    spec = _qlik(settings)
    catalog.run_object(settings, spec, sample="qlik_initial")
    with catalog.engine_session(settings) as engine:
        assert engine.duplicate_current_keys(spec, "datalake") == []
        rows = engine.read_table(spec, "datalake")
        tbl = engine.table(spec, "datalake")
        import pyarrow as pa

        tbl.append(pa.Table.from_pylist([rows[0]], schema=tbl.schema().as_arrow()))
        assert engine.duplicate_current_keys(spec, "datalake") == [rows[0]["key_hash"]]


def test_without_key_unique_no_datalake_key_test_runs(settings):
    data = _qlik(settings).model_dump(exclude_none=True)
    data["tests"]["generated"] = ["key_not_null", "types_parse"]
    spec = ObjectSpec.model_validate(data)
    run = catalog.run_object(settings, spec, sample="qlik_initial")[0]
    assert run["status"] == "succeeded", run["message"]
    assert not any(c["name"] == "key_unique" for c in run["checks"])


def test_drafting_checks_a_cdc_sample_by_key_and_sequence(settings):
    spec = _qlik(settings)
    feeds = qlik_cdc.feeds()["changes"]
    problems = check_against_sample(spec, feeds)
    assert not any("not unique" in p for p in problems), problems
    clash = [dict(feeds[0]), {**feeds[0], "amount": "9.99"}]
    clash[0]["header__operation"] = clash[1]["header__operation"] = "UPDATE"
    assert any("change sequence" in p for p in check_against_sample(spec, clash))


def test_drafting_ignores_header_differences_in_an_exact_repeat(settings):
    spec = _qlik(settings)
    row = qlik_cdc.feeds()["changes"][0]
    repeat = [dict(row), {**row, "header__stream_position": "elsewhere", "header__transaction_id": "other"}]
    assert not any("change sequence" in p for p in check_against_sample(spec, repeat))


def test_passing_messages_read_as_passes(settings):
    spec = _qlik(settings)
    rows = _rows(spec, ("001", "I", "a"), ("002", "U", "b"))
    assert _by_name(staging_checks(spec, rows, []))[("staging", "key_unique")].detail.startswith("every change")
    capped = current_key_unique(["k"] * 3, "datalake", "latest_row_indicator", limit=3)
    assert capped.detail.startswith("3+ keys")
