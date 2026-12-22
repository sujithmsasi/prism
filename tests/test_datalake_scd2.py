"""The datalake keeps SCD2 history by standard (new versions for new and changed rows, deletes closed);
append-only stays available per object, and an append-only table converts in place."""

from datetime import datetime, timedelta, timezone

import duckdb

from prism.core.config import DEFAULT_SCD2_OPEN_END
from tests.conftest import payment_term_spec
from prism.core import catalog
from prism.core.checks import Reconciliation
from prism.core.modelling import _current_state
from prism.engine.local_iceberg import LocalIcebergEngine

OPEN_END = datetime.fromisoformat(DEFAULT_SCD2_OPEN_END)
DOMAIN = "finance_accounting"
T0 = datetime(2026, 11, 1, tzinfo=timezone.utc)


def lake(spec, history):
    return spec.model_copy(update={"datalake": spec.datalake.model_copy(update={"history": history})})


def rows(spec, settings, values: dict[int, str], at=T0, op="I"):
    c = settings.col
    out = []
    for key, code in values.items():
        r = {col.name: None for col in spec.columns}
        r.update(payment_term_id=key, term_code=code, days_due=30, updated_at=at)
        r.update({c("batch_id"): f"b{at:%d}", c("load_timestamp"): at, c("record_hash"): f"{key}-{code}",
                  c("op_type"): op, c("schema_version"): 1, c("source_file"): "f.csv"})
        out.append(r)
    return out


def by_key(table_rows, key):
    return sorted((r for r in table_rows if r["payment_term_id"] == key), key=lambda r: r["record_effective_date"])


def test_seeded_specs_default_to_scd2_datalake(settings):
    for name in ("adyen_settlement_detail", "paninfo", "eft_bank_ack", "payment_in_transit"):
        assert catalog.load_object(settings, DOMAIN, name).datalake.history == "scd2"


def test_datalake_versions_changes_skips_repeats_and_closes_deletes(settings):
    spec = payment_term_spec(load_mode="incremental_file")
    engine = LocalIcebergEngine(settings)
    try:
        first = engine.merge_datalake(spec, rows(spec, settings, {1: "A", 2: "B"}), T0)
        assert (first.inserted, first.updated, first.skipped) == (2, 0, 0)
        t1 = T0 + timedelta(days=1)
        again = engine.merge_datalake(spec, rows(spec, settings, {1: "A", 2: "B"}, t1), t1)
        assert (again.inserted, again.updated, again.skipped) == (0, 0, 2)

        t2 = T0 + timedelta(days=2)
        changed = engine.merge_datalake(spec, rows(spec, settings, {1: "A2", 2: "B", 3: "C"}, t2), t2)
        assert (changed.inserted, changed.updated, changed.skipped) == (1, 1, 1)
        data = engine.read_table(spec, "datalake")
        assert len(data) == 4
        key1 = by_key(data, 1)
        assert [(r["term_code"], r["latest_row_indicator"]) for r in key1] == [("A", "N"), ("A2", "Y")]
        assert (key1[0]["record_expiration_date"], key1[1]["record_effective_date"], key1[1]["record_expiration_date"]) == (t2, t2, OPEN_END)
        assert key1[1]["load_date"] == t2.date()

        t3 = T0 + timedelta(days=3)
        gone = engine.merge_datalake(spec, rows(spec, settings, {2: "B", 9: "X"}, t3, op="D"), t3)
        assert (gone.inserted, gone.updated, gone.skipped) == (0, 1, 1)  # key 9 was never loaded
        key2 = by_key(engine.read_table(spec, "datalake"), 2)
        assert [(r["op_type"], r["latest_row_indicator"]) for r in key2] == [("I", "N"), ("D", "N")]
        assert key2[0]["record_expiration_date"] == t3

        current = _current_state(duckdb.connect(), spec, engine.load_arrow("datalake", spec.table_name), settings)
        assert sorted(current.column("term_code").to_pylist()) == ["A2", "C"]
    finally:
        engine.close()


def test_append_only_datalake_is_still_available(settings):
    spec = lake(payment_term_spec(), "append")
    engine = LocalIcebergEngine(settings)
    try:
        for day in range(2):
            at = T0 + timedelta(days=day)
            result = engine.merge_datalake(spec, rows(spec, settings, {1: "A", 2: "B"}, at), at)
            assert (result.inserted, result.updated, result.skipped) == (2, 0, 0)
        data = engine.read_table(spec, "datalake")
        assert len(data) == 4 and "latest_row_indicator" not in data[0]
    finally:
        engine.close()


def test_append_only_table_converts_to_scd2_in_place(settings):
    spec = payment_term_spec()
    engine = LocalIcebergEngine(settings)
    try:
        old = lake(spec, "append")
        t1, t2 = T0 + timedelta(days=1), T0 + timedelta(days=2)
        engine.merge_datalake(old, rows(old, settings, {1: "A", 2: "B"}), T0)
        engine.merge_datalake(old, rows(old, settings, {1: "A", 2: "B"}, t1), t1)  # a reprocessed copy
        engine.merge_datalake(old, rows(old, settings, {1: "A2"}, t2), t2)

        t3 = T0 + timedelta(days=3)
        result = engine.merge_datalake(spec, rows(spec, settings, {1: "A2", 2: "B2"}, t3), t3)
        assert (result.inserted, result.updated, result.skipped) == (0, 1, 1)
        data = engine.read_table(spec, "datalake")
        key1, key2 = by_key(data, 1), by_key(data, 2)
        assert [(r["term_code"], r["latest_row_indicator"]) for r in key1] == [("A", "N"), ("A2", "Y")]
        assert key1[0]["record_expiration_date"] == t2
        assert [(r["term_code"], r["latest_row_indicator"]) for r in key2] == [("B", "N"), ("B2", "Y")]
    finally:
        engine.close()


def test_reconciliation_explains_the_scd2_split():
    checks = {c.name: c for c in Reconciliation(44, 44, 44, 2, 2, 40, datalake_split=(2, 2, 40)).checks()}
    assert all(c.passed for c in checks.values())
    assert checks["staging_to_datalake"].detail == "staging 44 = datalake new 2 + changed 2 + unchanged 40"


def test_renamed_systems_move_existing_local_data(settings, monkeypatch):
    """A warehouse built when the systems were named after their method keeps its tables, runs and settings."""
    import json

    from prism.core import jdbc_source, local_systems, system_renames
    from prism.core.ledger import Ledger
    from prism.core.spec_io import dump_object_spec

    monkeypatch.delenv("PRISM_ERP_CORE_URL", raising=False)
    monkeypatch.delenv("PRISM_JDBC_EXTRACT_URL", raising=False)
    spec = payment_term_spec()
    old = spec.model_copy(update={"source": spec.source.model_copy(update={"system": "jdbc_extract_system"}),
                                  "spec_version": 2})
    assert old.table_name == "fin_jdbc_extract_system_payment_term"
    engine = LocalIcebergEngine(settings)
    engine.merge_datalake(old, rows(old, settings, {1: "A"}), T0)
    engine.merge_base(old, rows(old, settings, {1: "A"}), T0)
    engine.close()
    ledger = Ledger(settings.warehouse)
    ledger.mark_loaded(old.table_name, "abc", {"batch_id": "b1"})
    ledger.record_run({"object": "payment_term", "table": old.table_name, "status": "succeeded"})
    jdbc_source._state_path(settings).write_text(json.dumps({old.table_name: {"type": "raw", "value": 5}}))
    published = settings.warehouse / "_prism" / "published" / DOMAIN / "payment_term"
    published.mkdir(parents=True)
    (published / "v2.yaml").write_text(dump_object_spec(old), encoding="utf-8")
    (settings.landing / DOMAIN / "eft_files" / "ack").mkdir(parents=True)
    local_systems.write_env(settings, "PRISM_JDBC_EXTRACT_URL", "sqlite:///x.db")

    moved = system_renames.migrate(settings)
    assert ".env PRISM_JDBC_EXTRACT_URL -> PRISM_ERP_CORE_URL" in moved
    assert local_systems.env_file_value(settings, "PRISM_ERP_CORE_URL") == "sqlite:///x.db"
    assert (settings.landing / DOMAIN / "bank_gateway" / "ack").is_dir()
    live = catalog.load_object(settings, DOMAIN, "payment_term")
    assert (live.source.system, live.spec_version) == ("erp_core", 2)
    engine = LocalIcebergEngine(settings)
    try:
        assert engine.count(live, "base") == 1 and engine.count(live, "datalake") == 1
    finally:
        engine.close()
    assert Ledger(settings.warehouse).loaded_before("fin_erp_core_payment_term", "abc") == {"batch_id": "b1"}
    assert Ledger(settings.warehouse).runs()[-1]["table"] == "fin_erp_core_payment_term"
    assert jdbc_source.watermark(settings, live) == 5
    assert system_renames.migrate(settings) == []  # only once


def without(spec, name):
    return spec.model_copy(update={"columns": [c for c in spec.columns if c.name != name]})


def test_closing_a_version_keeps_values_of_columns_the_spec_no_longer_has(settings):
    """A column taken out of the spec stays in the table. Closing an old version must not blank its value."""
    spec = payment_term_spec(load_mode="incremental_file")
    engine = LocalIcebergEngine(settings)
    try:
        engine.merge_datalake(spec, rows(spec, settings, {1: "A", 2: "B", 3: "C"}), T0)
        later, t1, t2 = without(spec, "days_due"), T0 + timedelta(days=1), T0 + timedelta(days=2)
        engine.merge_datalake(later, rows(later, settings, {1: "A2"}, t1), t1)
        old = by_key(engine.read_table(later, "datalake"), 1)[0]
        assert (old["latest_row_indicator"], old["days_due"]) == ("N", 30)
        keys = {r["payment_term_id"]: r["key_hash"] for r in engine.read_table(later, "datalake")}
        assert engine.close_missing_keys(later, {keys[1], keys[2]}, t2) == 1
        assert by_key(engine.read_table(later, "datalake"), 3)[0]["days_due"] == 30
        assert engine.close_rows(later, "key_hash", {keys[2]: t2}, set()) == 1
        assert by_key(engine.read_table(later, "datalake"), 2)[0]["days_due"] == 30
    finally:
        engine.close()


def test_closing_a_base_version_keeps_values_of_columns_the_spec_no_longer_has(settings):
    spec = payment_term_spec(load_mode="incremental_file", base={"enabled": True, "history": "scd2"})
    engine = LocalIcebergEngine(settings)
    try:
        engine.merge_base(spec, rows(spec, settings, {1: "A"}), T0)
        later, t1 = without(spec, "days_due"), T0 + timedelta(days=1)
        engine.merge_base(later, rows(later, settings, {1: "A2"}, t1), t1)
        assert [r["days_due"] for r in by_key(engine.read_table(later, "base"), 1)] == [30, None]
    finally:
        engine.close()
